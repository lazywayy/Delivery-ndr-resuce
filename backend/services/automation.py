"""Background automation: NDR ingestion/polling, reminder scheduling, and uncertain-write reconciliation."""

from __future__ import annotations

import logging
import threading
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.agent.orchestrator import ConversationOrchestrator
from backend.agent.tools import ResolutionTools
from backend.config import Settings, get_settings
from backend.db.database import SessionLocal
from backend.db.models import Conversation, NDREvent, Shipment
from backend.db.repositories import record_timeline
from backend.integrations.tms_client import TMSClient, TMSError

logger = logging.getLogger(__name__)


def ingest_ndr_event(
    db: Session,
    tms: TMSClient,
    raw: dict[str, Any],
    *,
    company_id: str,
    source: str = "webhook",
    auto_start_conversation: bool = True,
) -> dict[str, Any]:
    """Validate, deduplicate, persist an NDR event, and optionally initiate outreach."""
    if not company_id or not company_id.strip():
        raise ValueError("A valid company_id is required.")
    ndr_id = (raw.get("ndr_id") or "").strip()
    awb = (raw.get("awb") or "").strip()
    if not ndr_id or not awb:
        return {"status": "ignored", "reason": "missing_ndr_id_or_awb"}

    existing_ndr = db.execute(
        select(NDREvent).where(
            NDREvent.company_id == company_id,
            NDREvent.ndr_id == ndr_id,
        )
    ).scalar_one_or_none()
    if existing_ndr:
        return {"status": "duplicate", "ndr_id": ndr_id, "awb": awb}

    # Fetch remote shipment details if live TMS mode and payload is minimal
    cust = raw.get("customer") or {}
    addr = raw.get("address") or {}
    shipment = db.execute(
        select(Shipment).where(
            Shipment.company_id == company_id,
            Shipment.awb == awb,
        )
    ).scalar_one_or_none()
    if not shipment:
        remote: dict[str, Any] = {}
        if tms.live_mode and not cust:
            try:
                remote = tms.get_shipment(awb, use_cache=False)
            except TMSError as exc:
                logger.warning("Could not fetch remote shipment %s during ingest: %s", awb, exc)
        r_addr = remote.get("address") or addr
        shipment = Shipment(
            company_id=company_id,
            awb=awb,
            brand=raw.get("brand") or remote.get("brand") or "Unknown",
            status="ndr_open",
            payment_mode=raw.get("payment_mode") or remote.get("payment_mode") or "COD",
            cod_amount=int(raw.get("cod_amount") or remote.get("cod_amount") or 0),
            attempt_no=int(raw.get("attempt_no") or remote.get("delivery_attempts") or 1),
            customer_name=cust.get("name") or raw.get("customer_name") or "",
            customer_phone=cust.get("phone") or raw.get("customer_phone") or "",
            preferred_language=cust.get("preferred_language") or raw.get("language"),
            address_line1=r_addr.get("line1") or raw.get("address_line1") or "",
            address_landmark=r_addr.get("landmark") or "",
            city=r_addr.get("city") or raw.get("city") or "",
            pincode=str(r_addr.get("pincode") or raw.get("pincode") or ""),
            items=raw.get("items") or remote.get("items") or [],
        )
        db.add(shipment)
        db.flush()

    ev = NDREvent(
        company_id=company_id,
        ndr_id=ndr_id,
        awb=awb,
        reason_code=raw.get("reason_code") or "CUSTOMER_NOT_REACHABLE",
        courier_remark=raw.get("courier_remark") or "",
        attempt_no=int(raw.get("attempt_no") or 1),
        attempted_at=raw.get("attempted_at") or datetime.now(timezone.utc).isoformat(),
        status="open",
        source=source,
    )
    db.add(ev)
    record_timeline(
        db,
        company_id,
        awb,
        "ndr_created",
        f"NDR ingested ({ev.reason_code}) via {source}.",
        actor="tms",
        meta={"ndr_id": ndr_id, "source": source},
    )
    db.commit()

    # Never contact opted-out customers or create duplicate active conversations for the same NDR
    if not auto_start_conversation or shipment.opted_out:
        return {"status": "ingested", "ndr_id": ndr_id, "awb": awb, "conversation_started": False, "opted_out": shipment.opted_out}

    active_conv = db.execute(
        select(Conversation).where(
            Conversation.company_id == company_id,
            Conversation.ndr_id == ndr_id,
            Conversation.state != "closed",
        )
    ).scalar_one_or_none()
    if active_conv:
        return {"status": "ingested", "ndr_id": ndr_id, "awb": awb, "conversation_started": False, "conversation_id": active_conv.id}

    orch = ConversationOrchestrator(db, tms, company_id=company_id)
    conv, _ = orch.start_conversation(
        awb=awb,
        ndr_id=ndr_id,
        reason_code=ev.reason_code,
        language=shipment.preferred_language,
    )
    return {"status": "ingested", "ndr_id": ndr_id, "awb": awb, "conversation_started": True, "conversation_id": conv.id}


def process_due_reminders(
    db: Session,
    tms: TMSClient,
    *,
    company_id: str,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Find one company's due conversations and send max 1 reminder or escalate."""
    if not company_id or not company_id.strip():
        raise ValueError("A valid company_id is required.")
    ref = now or datetime.now(timezone.utc)
    due = db.execute(
        select(Conversation).where(
            Conversation.company_id == company_id,
            Conversation.state == "awaiting_reply",
            Conversation.opted_out.is_(False),
            Conversation.human_takeover.is_(False),
            Conversation.next_reminder_at.is_not(None),
            Conversation.next_reminder_at <= ref,
        )
    ).scalars().all()

    orch = ConversationOrchestrator(db, tms, company_id=company_id)
    reminded = 0
    escalated = 0
    for conv in due:
        res = orch.trigger_reminder(conv.id)
        if res.get("status") == "reminder_sent":
            reminded += 1
        elif res.get("status") == "handed_to_ops":
            escalated += 1

    return {"checked": len(due), "reminded": reminded, "escalated": escalated}


def schedule_next_reminder(conv: Conversation, settings: Settings | None = None) -> None:
    cfg = settings or get_settings()
    delay = timedelta(minutes=max(1, cfg.reminder_delay_minutes))
    conv.next_reminder_at = datetime.now(timezone.utc) + delay
    conv.expires_at = datetime.now(timezone.utc) + (delay * 2)


class BackgroundWorker:
    """Lightweight daemon loop for NDR polling, due reminders, and uncertain-write reconciliation."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if not self.settings.enable_background_workers:
            return
        raise RuntimeError(
            "Background workers cannot start until per-company TMS credentials "
            "and tenant-scoped worker scheduling are implemented."
        )

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=3)

    def _run(self) -> None:
        raise RuntimeError(
            "Background worker execution is disabled until per-company TMS "
            "credentials and tenant-scoped scheduling are implemented."
        )
