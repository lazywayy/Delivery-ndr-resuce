"""Core FastAPI REST routes for shipments, conversations, ops takeover, metrics, and audit."""

from __future__ import annotations

from typing import Any
from uuid import NAMESPACE_URL, uuid5

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.agent.orchestrator import ConversationOrchestrator
from backend.agent.tools import ResolutionTools
from backend.api.schemas import (
    CustomerMessageRequest,
    ManualActionRequest,
    OperatorMessageRequest,
    StartConversationRequest,
    TakeoverRequest,
)
from backend.db.database import get_db
from backend.db.models import (
    Conversation,
    IdempotencyRecord,
    Message,
    NDREvent,
    Shipment,
    TMSAuditLog,
    TimelineEvent,
)
from backend.db.tenants import DEV_COMPANY_ID
from backend.db.repositories import (
    append_message,
    compute_metrics,
    list_shipments,
    record_audit,
    record_timeline,
)
from backend.integrations.tms_client import TMSClient, TMSError
from backend.security.auth import AuthContext, require_admin, require_operator, verify_webhook_signature
from backend.services.automation import ingest_ndr_event, process_due_reminders

router = APIRouter(prefix="/api", tags=["ndr-rescue"])


def get_tms(
    db: Session = Depends(get_db),
    auth: AuthContext = Depends(require_operator),
) -> TMSClient:
    def _audit(method, path, status_code, req_body, resp_body, idem_key, duration_ms):
        record_audit(db, auth.company_id, method, path, status_code, req_body, resp_body, idem_key, duration_ms)

    return TMSClient(audit_callback=_audit)


def _serialize_conv(conv: Conversation, db: Session) -> dict[str, Any]:
    msgs = db.execute(
        select(Message).where(
            Message.company_id == conv.company_id,
            Message.conversation_id == conv.id,
        ).order_by(Message.id)
    ).scalars().all()
    return {
        "id": conv.id,
        "awb": conv.awb,
        "ndr_id": conv.ndr_id,
        "reason_code": conv.reason_code,
        "language": conv.language,
        "state": conv.state,
        "outcome": conv.outcome,
        "last_action": conv.last_action,
        "pending_action": conv.pending_action,
        "collected_slots": conv.collected_slots,
        "reminder_count": conv.reminder_count,
        "human_takeover": conv.human_takeover,
        "opted_out": conv.opted_out,
        "estimated_cost_inr": conv.estimated_cost_inr,
        "created_at": conv.created_at.isoformat() if conv.created_at else None,
        "resolved_at": conv.resolved_at.isoformat() if conv.resolved_at else None,
        "messages": [
            {
                "id": m.id,
                "role": m.role,
                "content": m.content,
                "language": m.language,
                "intent": m.intent,
                "action": m.action,
                "created_at": m.created_at.isoformat() if m.created_at else None,
            }
            for m in msgs
        ],
    }


@router.get("/metrics")
def get_metrics(
    auth: AuthContext = Depends(require_operator),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return compute_metrics(db, company_id=auth.company_id)


@router.get("/shipments")
def get_shipments(
    search: str | None = Query(default=None),
    status: str | None = Query(default=None),
    brand: str | None = Query(default=None),
    reason_code: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    auth: AuthContext = Depends(require_operator),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    items, total = list_shipments(
        db,
        company_id=auth.company_id,
        search=search,
        status=status,
        brand=brand,
        reason_code=reason_code,
        limit=limit,
        offset=offset,
    )
    return {"items": items, "total": total, "limit": limit, "offset": offset}


@router.get("/shipments/{awb}")
def get_shipment_detail(
    awb: str,
    auth: AuthContext = Depends(require_operator),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    s = db.execute(
        select(Shipment).where(
            Shipment.company_id == auth.company_id,
            Shipment.awb == awb,
        )
    ).scalar_one_or_none()
    if not s:
        raise HTTPException(status_code=404, detail=f"Shipment {awb} not found")

    ndrs = db.execute(
        select(NDREvent).where(
            NDREvent.company_id == auth.company_id,
            NDREvent.awb == awb,
        ).order_by(NDREvent.created_at.desc())
    ).scalars().all()
    timeline = db.execute(
        select(TimelineEvent).where(
            TimelineEvent.company_id == auth.company_id,
            TimelineEvent.awb == awb,
        ).order_by(TimelineEvent.id)
    ).scalars().all()
    convs = db.execute(
        select(Conversation).where(
            Conversation.company_id == auth.company_id,
            Conversation.awb == awb,
            Conversation.is_eval.is_(False),
        ).order_by(Conversation.updated_at.desc())
    ).scalars().all()

    return {
        "awb": s.awb,
        "brand": s.brand,
        "status": s.status,
        "payment_mode": s.payment_mode,
        "cod_amount": s.cod_amount,
        "attempt_no": s.attempt_no,
        "customer": {
            "name": s.customer_name,
            "phone_masked": f"******{s.customer_phone[-4:]}" if len(s.customer_phone) >= 4 else "******",
            "preferred_language": s.preferred_language,
        },
        "address": {
            "line1": s.address_line1,
            "landmark": s.address_landmark,
            "city": s.city,
            "pincode": s.pincode,
        },
        "items": s.items,
        "scheduled_date": s.scheduled_date,
        "scheduled_slot": s.scheduled_slot,
        "rto_reason": s.rto_reason,
        "opted_out": s.opted_out,
        "ndr_events": [
            {
                "ndr_id": e.ndr_id,
                "reason_code": e.reason_code,
                "courier_remark": e.courier_remark,
                "attempt_no": e.attempt_no,
                "attempted_at": e.attempted_at,
                "status": e.status,
            }
            for e in ndrs
        ],
        "timeline": [
            {
                "id": t.id,
                "event_type": t.event_type,
                "detail": t.detail,
                "actor": t.actor,
                "meta": t.meta,
                "created_at": t.created_at.isoformat() if t.created_at else None,
            }
            for t in timeline
        ],
        "conversations": [_serialize_conv(c, db) for c in convs],
    }


@router.get("/conversations")
def list_conversations(
    outcome: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    auth: AuthContext = Depends(require_operator),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    stmt = select(Conversation).where(
        Conversation.company_id == auth.company_id,
        Conversation.is_eval.is_(False),
    )
    if outcome and outcome != "all":
        stmt = stmt.where(Conversation.outcome == outcome)
    rows = db.execute(stmt.order_by(Conversation.updated_at.desc()).limit(limit)).scalars().all()
    return {"items": [_serialize_conv(c, db) for c in rows], "total": len(rows)}


@router.post("/conversations", status_code=201, dependencies=[Depends(require_operator)])
def start_conversation(
    body: StartConversationRequest,
    auth: AuthContext = Depends(require_operator),
    db: Session = Depends(get_db),
    tms: TMSClient = Depends(get_tms),
) -> dict[str, Any]:
    orch = ConversationOrchestrator(db, tms, company_id=auth.company_id)
    try:
        conv, greeting = orch.start_conversation(
            awb=body.awb,
            ndr_id=body.ndr_id,
            reason_code=body.reason_code,
            language=body.language,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    data = _serialize_conv(conv, db)
    data["reply"] = greeting
    return data


@router.get("/conversations/{conversation_id}")
def get_conversation(
    conversation_id: str,
    auth: AuthContext = Depends(require_operator),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    conv = db.execute(
        select(Conversation).where(
            Conversation.company_id == auth.company_id,
            Conversation.id == conversation_id,
            Conversation.is_eval.is_(False),
        )
    ).scalar_one_or_none()
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return _serialize_conv(conv, db)


@router.post("/conversations/{conversation_id}/messages", dependencies=[Depends(require_operator)])
def send_customer_message(
    conversation_id: str,
    body: CustomerMessageRequest,
    auth: AuthContext = Depends(require_operator),
    db: Session = Depends(get_db),
    tms: TMSClient = Depends(get_tms),
) -> dict[str, Any]:
    orch = ConversationOrchestrator(db, tms, company_id=auth.company_id)
    try:
        result = orch.handle_customer_message(conversation_id, body.message)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    data = _serialize_conv(result["conversation"], db)
    data["reply"] = result["reply"]
    data["action"] = result["action"]
    data["suppressed"] = result["suppressed"]
    return data


@router.post("/conversations/{conversation_id}/reminder", dependencies=[Depends(require_operator)])
def send_reminder(
    conversation_id: str,
    auth: AuthContext = Depends(require_operator),
    db: Session = Depends(get_db),
    tms: TMSClient = Depends(get_tms),
) -> dict[str, Any]:
    orch = ConversationOrchestrator(db, tms, company_id=auth.company_id)
    try:
        return orch.trigger_reminder(conversation_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/conversations/{conversation_id}/takeover")
def toggle_takeover(
    conversation_id: str,
    body: TakeoverRequest,
    auth: AuthContext = Depends(require_operator),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    conv = db.execute(
        select(Conversation).where(
            Conversation.company_id == auth.company_id,
            Conversation.id == conversation_id,
            Conversation.is_eval.is_(False),
        )
    ).scalar_one_or_none()
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")
    conv.human_takeover = body.enabled
    conv.operator_id = auth.operator_id if body.enabled else None
    record_timeline(
        db,
        auth.company_id,
        conv.awb,
        "human_takeover_toggled",
        f"Human takeover {'enabled' if body.enabled else 'released'} by {auth.operator_id}.",
        actor="operator",
        meta={"conversation_id": conv.id, "enabled": body.enabled, "operator_id": auth.operator_id},
    )
    db.commit()
    return _serialize_conv(conv, db)


@router.post("/conversations/{conversation_id}/operator-message")
def send_operator_message(
    conversation_id: str,
    body: OperatorMessageRequest,
    auth: AuthContext = Depends(require_operator),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    conv = db.execute(
        select(Conversation).where(
            Conversation.company_id == auth.company_id,
            Conversation.id == conversation_id,
            Conversation.is_eval.is_(False),
        )
    ).scalar_one_or_none()
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")
    if conv.opted_out:
        raise HTTPException(status_code=400, detail="Customer has opted out (STOP); cannot send messages.")
    conv.human_takeover = True
    conv.operator_id = auth.operator_id
    conv.next_reminder_at = None
    conv.resolved_by = "human"
    append_message(
        db,
        company_id=auth.company_id,
        conversation_id=conv.id,
        role="operator",
        content=body.message,
        language=conv.language,
        intent="operator_reply",
    )
    record_timeline(
        db,
        auth.company_id,
        conv.awb,
        "operator_message",
        f"Manual operator reply sent by {auth.operator_id}.",
        actor="operator",
        meta={"conversation_id": conv.id, "operator_id": auth.operator_id},
    )
    db.commit()
    return _serialize_conv(conv, db)


@router.post("/shipments/{awb}/manual-action")
def manual_action(
    awb: str,
    body: ManualActionRequest,
    auth: AuthContext = Depends(require_operator),
    db: Session = Depends(get_db),
    tms: TMSClient = Depends(get_tms),
) -> dict[str, Any]:
    allowed_actions = {"reattempt", "address_update", "prepaid", "rto", "opt_out"}
    if body.action not in allowed_actions:
        raise HTTPException(status_code=400, detail=f"Unsupported action: {body.action}")

    shipment = db.execute(
        select(Shipment).where(
            Shipment.company_id == auth.company_id,
            Shipment.awb == awb,
        )
    ).scalar_one_or_none()
    if not shipment:
        raise HTTPException(status_code=404, detail="Shipment not found")

    # Stable per-company/per-shipment ID preserves logical idempotency across requests.
    conv_id = "OPS-" + uuid5(
        NAMESPACE_URL,
        f"ndr-rescue:manual-operations:{auth.company_id}:{shipment.awb}",
    ).hex

    conv = db.execute(
        select(Conversation).where(
            Conversation.company_id == auth.company_id,
            Conversation.id == conv_id,
        )
    ).scalar_one_or_none()

    if conv is None:
        conv = Conversation(
            id=conv_id,
            company_id=auth.company_id,
            awb=shipment.awb,
            ndr_id=None,
            reason_code="operator_manual_action",
            language="en",
            state="operator_managed",
            outcome="open",
            is_eval=False,
        )
        db.add(conv)
        db.flush()

    tools = ResolutionTools(db, tms, company_id=auth.company_id)

    if body.action == "reattempt":
        if not body.date or not body.slot:
            raise HTTPException(status_code=400, detail="date and slot required")
        res = tools.execute_reattempt(
            shipment=shipment,
            conversation_id=conv_id,
            target_date=body.date,
            slot=body.slot,
            note=f"Operator ({auth.operator_id}) manual reschedule",
            actor="operator",
        )
    elif body.action == "address_update":
        res = tools.execute_address_update(
            shipment=shipment,
            conversation_id=conv_id,
            line1=body.line1 or "",
            landmark=body.landmark or "",
            city=body.city or shipment.city,
            pincode=body.pincode or "",
            actor="operator",
        )
    elif body.action == "prepaid":
        res = tools.execute_prepaid_switch(
            shipment=shipment,
            conversation_id=conv_id,
            actor="operator",
        )
    elif body.action == "rto":
        res = tools.execute_rto(
            shipment=shipment,
            conversation_id=conv_id,
            reason=body.reason or "operator_rto",
            actor="operator",
        )
    else:
        res = tools.execute_opt_out(
            shipment=shipment,
            conversation_id=conv_id,
            actor="operator",
        )

    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("error", "Action failed"))
    return res

@router.post("/webhooks/ndr", dependencies=[Depends(verify_webhook_signature)])
def ndr_webhook(
    payload: dict[str, Any],
    db: Session = Depends(get_db),
    tms: TMSClient = Depends(get_tms),
) -> dict[str, Any]:
    """Automatic NDR event ingestion endpoint (supports authenticated TMS webhooks)."""
    data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
    return ingest_ndr_event(
        db,
        tms,
        data,
        company_id=DEV_COMPANY_ID,
        source="webhook",
        auto_start_conversation=True,
    )


@router.post("/ops/run-reminders")
def run_due_reminders(
    auth: AuthContext = Depends(require_operator),
    db: Session = Depends(get_db),
    tms: TMSClient = Depends(get_tms),
) -> dict[str, Any]:
    return process_due_reminders(db, tms, company_id=auth.company_id)


@router.post("/ops/reconcile")
def reconcile_uncertain(
    auth: AuthContext = Depends(require_admin),
    db: Session = Depends(get_db),
    tms: TMSClient = Depends(get_tms),
) -> dict[str, Any]:
    results = ResolutionTools(db, tms, company_id=auth.company_id).reconcile_all_uncertain()
    return {"checked": len(results), "results": results}


@router.get("/pincodes/{pincode}")
def check_pincode(
    pincode: str,
    _auth: AuthContext = Depends(require_operator),
    tms: TMSClient = Depends(get_tms),
) -> dict[str, Any]:
    try:
        return tms.check_pincode(pincode)
    except TMSError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.get("/audit-logs")
def get_audit_logs(
    limit: int = Query(default=50, ge=1, le=200),
    auth: AuthContext = Depends(require_operator),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    rows = db.execute(
        select(TMSAuditLog)
        .where(TMSAuditLog.company_id == auth.company_id)
        .order_by(TMSAuditLog.id.desc())
        .limit(limit)
    ).scalars().all()
    return {
        "items": [
            {
                "id": r.id,
                "method": r.method,
                "path": r.path,
                "status_code": r.status_code,
                "idempotency_key": r.idempotency_key,
                "request_redacted": r.request_redacted,
                "response_redacted": r.response_redacted,
                "duration_ms": r.duration_ms,
                "created_at": r.created_at.isoformat() if r.created_at else None,
            }
            for r in rows
        ]
    }


@router.get("/idempotency-records")
def get_idempotency_records(
    limit: int = Query(default=50, ge=1, le=200),
    auth: AuthContext = Depends(require_operator),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    rows = db.execute(
        select(IdempotencyRecord)
        .where(IdempotencyRecord.company_id == auth.company_id)
        .order_by(IdempotencyRecord.created_at.desc())
        .limit(limit)
    ).scalars().all()
    return {
        "items": [
            {
                "idempotency_key": r.idempotency_key,
                "awb": r.awb,
                "conversation_id": r.conversation_id,
                "action_type": r.action_type,
                "status": r.status,
                "created_at": r.created_at.isoformat() if r.created_at else None,
            }
            for r in rows
        ]
    }


@router.get("/brands")
def get_brands(
    auth: AuthContext = Depends(require_operator),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    rows = db.execute(
        select(Shipment.brand)
        .where(Shipment.company_id == auth.company_id)
        .distinct()
        .order_by(Shipment.brand)
    ).scalars().all()
    return {"brands": list(rows)}


@router.post("/tms/sync")
def sync_from_tms(
    auth: AuthContext = Depends(require_admin),
    db: Session = Depends(get_db),
    tms: TMSClient = Depends(get_tms),
) -> dict[str, Any]:
    """Pull open NDR events from live TMS sandbox (paginated)."""
    if not tms.live_mode:
        return {"mode": "local_sandbox", "synced": 0, "detail": "Set TMS_API_KEY in .env to sync from live TMS sandbox."}
    try:
        events = tms.list_all_ndrs(status="open", per_page=50)
    except TMSError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    added = 0
    for raw in events:
        ndr_id = raw.get("ndr_id")
        awb = raw.get("awb")
        if not ndr_id or not awb:
            continue
        shipment = db.execute(
            select(Shipment).where(
                Shipment.company_id == auth.company_id,
                Shipment.awb == awb,
            )
        ).scalar_one_or_none()
        if not shipment:
            cust = raw.get("customer") or {}
            addr = raw.get("address") or {}
            db.add(
                Shipment(
                    company_id=auth.company_id,
                    awb=awb,
                    brand=raw.get("brand", "Unknown"),
                    status="ndr_open",
                    payment_mode=raw.get("payment_mode", "COD"),
                    cod_amount=int(raw.get("cod_amount") or 0),
                    attempt_no=int(raw.get("attempt_no") or 1),
                    customer_name=cust.get("name") or raw.get("customer_name", ""),
                    customer_phone=cust.get("phone") or raw.get("customer_phone", ""),
                    preferred_language=cust.get("preferred_language") or raw.get("language"),
                    address_line1=addr.get("line1") or raw.get("address_line1", ""),
                    city=addr.get("city") or raw.get("city", ""),
                    pincode=str(addr.get("pincode") or raw.get("pincode", "")),
                    items=raw.get("items") or [],
                )
            )
        existing_ndr = db.execute(
            select(NDREvent).where(
                NDREvent.company_id == auth.company_id,
                NDREvent.ndr_id == ndr_id,
            )
        ).scalar_one_or_none()
        if not existing_ndr:
            db.add(
                NDREvent(
                    company_id=auth.company_id,
                    ndr_id=ndr_id,
                    awb=awb,
                    reason_code=raw.get("reason_code", "CUSTOMER_NOT_REACHABLE"),
                    courier_remark=raw.get("courier_remark", ""),
                    attempt_no=int(raw.get("attempt_no") or 1),
                    attempted_at=raw.get("attempted_at", ""),
                    status="open",
                    source="tms_live",
                )
            )
            added += 1
    db.commit()
    return {"mode": "live", "fetched": len(events), "added": added}
