"""Mandatory evaluation endpoints required by the assignment.

- POST /api/eval/conversations        {"awb": "SHIPMENT_AWB", "tms_api_key": "YOUR_TMS_KEY"}
- POST /api/eval/conversations/{id}/messages  {"text": "Please deliver tomorrow"}

Supports BOTH evaluator-supplied live TMS keys (strictly tenant-isolated in TenantKeyVault,
never written to DB or logs) AND local seeded sandbox mode.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Header, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.agent.orchestrator import ConversationOrchestrator
from backend.api.schemas import (
    EvalConversationResponse,
    EvalMessageRequest,
    EvalStartRequest,
)
from backend.config import get_settings
from backend.db.database import get_db
from backend.db.models import Conversation, Message, NDREvent, Shipment
from backend.db.repositories import record_audit
from backend.integrations.tms_client import TMSClient, TMSError
from backend.security.pii import tenant_key_vault

eval_router = APIRouter(prefix="/api/eval", tags=["evaluation"])


def _make_scoped_tms(db: Session, api_key: str | None = None) -> TMSClient:
    settings = get_settings()
    if api_key:
        scoped_settings = settings.model_copy(update={"tms_api_key": api_key})
    else:
        scoped_settings = settings

    def _audit(method, path, status_code, req_body, resp_body, idem_key, duration_ms):
        record_audit(db, method, path, status_code, req_body, resp_body, idem_key, duration_ms)

    return TMSClient(settings=scoped_settings, audit_callback=_audit, force_live=bool(api_key))


def _build_eval_response(
    conv: Conversation,
    db: Session,
    reply: str = "",
    action: str | None = None,
) -> EvalConversationResponse:
    msgs = db.execute(
        select(Message).where(Message.conversation_id == conv.id).order_by(Message.id)
    ).scalars().all()
    return EvalConversationResponse(
        id=conv.id,
        conversation_id=conv.id,
        awb=conv.awb,
        reason_code=conv.reason_code,
        language=conv.language,
        state=conv.state,
        outcome=conv.outcome,
        action=action or conv.last_action,
        reply=reply,
        opted_out=conv.opted_out,
        human_takeover=conv.human_takeover,
        reminder_count=conv.reminder_count,
        messages=[
            {
                "role": m.role,
                "content": m.content,
                "language": m.language,
                "intent": m.intent,
                "action": m.action,
            }
            for m in msgs
        ],
    )


def _sync_remote_shipment_and_ndr(
    db: Session,
    tms: TMSClient,
    awb: str,
) -> tuple[Shipment, str | None, str | None]:
    """Fetch actual shipment & NDR event from TMS using the evaluator's scoped key."""
    remote_ship = tms.get_shipment(awb, use_cache=False)
    ndr_page = tms.list_ndr_page(status="", awb=awb, page=1, per_page=10)
    ndr_items = ndr_page.get("data") or ndr_page.get("items") or []
    ndr = ndr_items[0] if ndr_items else {}

    addr = remote_ship.get("address") or ndr.get("address") or {}
    cust = remote_ship.get("customer") or ndr.get("customer") or {}
    reason_code = ndr.get("reason_code") or remote_ship.get("reason_code") or "CUSTOMER_NOT_REACHABLE"
    ndr_id = ndr.get("ndr_id")
    lang = cust.get("preferred_language") or ndr.get("language") or remote_ship.get("language")

    shipment = db.get(Shipment, awb)
    if not shipment:
        shipment = Shipment(
            awb=awb,
            brand=remote_ship.get("brand") or ndr.get("brand") or "Unknown",
            status=remote_ship.get("status") or "ndr_open",
            payment_mode=remote_ship.get("payment_mode") or ndr.get("payment_mode") or "COD",
            cod_amount=int(remote_ship.get("cod_amount") or ndr.get("cod_amount") or 0),
            attempt_no=int(remote_ship.get("delivery_attempts") or ndr.get("attempt_no") or 1),
            customer_name=cust.get("name") or ndr.get("customer_name") or "",
            customer_phone=cust.get("phone") or ndr.get("customer_phone") or "",
            preferred_language=lang,
            address_line1=addr.get("line1") or "",
            address_landmark=addr.get("landmark") or "",
            city=addr.get("city") or "",
            pincode=str(addr.get("pincode") or ""),
            items=remote_ship.get("items") or ndr.get("items") or [],
        )
        db.add(shipment)
    else:
        shipment.status = remote_ship.get("status") or shipment.status
        shipment.payment_mode = remote_ship.get("payment_mode") or shipment.payment_mode
        if lang:
            shipment.preferred_language = lang

    if ndr_id and not db.get(NDREvent, ndr_id):
        db.add(
            NDREvent(
                ndr_id=ndr_id,
                awb=awb,
                reason_code=reason_code,
                courier_remark=ndr.get("courier_remark") or "",
                attempt_no=int(ndr.get("attempt_no") or 1),
                attempted_at=ndr.get("attempted_at") or "",
                status=ndr.get("status") or "open",
                source="tms_eval",
            )
        )
    db.flush()
    return shipment, ndr_id, reason_code


@eval_router.post("/conversations", response_model=EvalConversationResponse, status_code=201)
def create_eval_conversation(
    body: EvalStartRequest,
    db: Session = Depends(get_db),
) -> EvalConversationResponse:
    awb = body.awb
    reason_code = body.reason_code
    ndr_id = body.ndr_id
    eval_key = (body.tms_api_key or "").strip() or None
    tenant_key_hash: str | None = None

    tms = _make_scoped_tms(db, api_key=eval_key)

    # If evaluator provides tms_api_key + awb, ALWAYS fetch real shipment/NDR from TMS first
    if eval_key and awb:
        try:
            _ship, fetched_ndr_id, fetched_reason = _sync_remote_shipment_and_ndr(db, tms, awb)
            ndr_id = ndr_id or fetched_ndr_id
            reason_code = reason_code or fetched_reason
        except TMSError as exc:
            raise HTTPException(status_code=502, detail=f"Failed to fetch shipment/NDR from TMS: {exc}") from exc

    if not awb and ndr_id:
        ev = db.get(NDREvent, ndr_id)
        if ev:
            awb = ev.awb
            reason_code = reason_code or ev.reason_code

    if not awb:
        if reason_code:
            ev = db.execute(
                select(NDREvent).where(NDREvent.reason_code == reason_code).limit(1)
            ).scalar_one_or_none()
            if ev:
                awb = ev.awb
                ndr_id = ev.ndr_id
        if not awb or body.brand or body.city:
            awb = f"DLVEVAL{uuid.uuid4().hex[:8].upper()}"
            db.add(
                Shipment(
                    awb=awb,
                    brand=body.brand or "EvalBrand",
                    status="ndr_open",
                    payment_mode="COD",
                    cod_amount=body.cod_amount or 799,
                    attempt_no=1,
                    customer_name="Eval Customer",
                    customer_phone="9000000000",
                    preferred_language=body.language,
                    address_line1="12, MG Road",
                    city=body.city or "Bengaluru",
                    pincode="560038",
                )
            )
            db.flush()

    conv_id = body.conversation_id or f"CONV-{uuid.uuid4().hex[:10].upper()}"
    if eval_key:
        tenant_key_hash = tenant_key_vault.set_key(conv_id, eval_key)

    orch = ConversationOrchestrator(db, tms)
    try:
        conv, greeting = orch.start_conversation(
            awb=awb,
            ndr_id=ndr_id,
            reason_code=reason_code,
            language=body.language,
            is_eval=True,
            conversation_id=conv_id,
            tenant_key_hash=tenant_key_hash,
        )
    except ValueError as exc:
        if eval_key:
            tenant_key_vault.delete_key(conv_id)
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    return _build_eval_response(conv, db, reply=greeting, action="greeting")


@eval_router.post("/conversations/{conversation_id}/messages", response_model=EvalConversationResponse)
def post_eval_message(
    conversation_id: str,
    body: EvalMessageRequest,
    x_tms_api_key: str | None = Header(default=None, alias="X-TMS-API-Key"),
    db: Session = Depends(get_db),
) -> EvalConversationResponse:
    text = body.get_text()
    if not text:
        raise HTTPException(status_code=400, detail="Message text is required.")

    # Resolve tenant-scoped TMS key: prefer explicit header, else in-memory vault for this conversation
    scoped_key = (x_tms_api_key or "").strip() or tenant_key_vault.get_key(conversation_id)
    tms = _make_scoped_tms(db, api_key=scoped_key)

    orch = ConversationOrchestrator(db, tms)
    try:
        result = orch.handle_customer_message(conversation_id, text)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    return _build_eval_response(
        result["conversation"],
        db,
        reply=result["reply"],
        action=result["action"],
    )
