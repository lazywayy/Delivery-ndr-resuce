"""Clean repository helpers wrapping SQLAlchemy session operations."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from backend.db.models import (
    Conversation,
    IdempotencyRecord,
    Message,
    NDREvent,
    Shipment,
    TMSAuditLog,
    TimelineEvent,
)
from backend.security.pii import redact_dict


def payload_fingerprint(payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def record_timeline(
    db: Session,
    company_id: str,
    awb: str,
    event_type: str,
    detail: str,
    actor: str = "system",
    meta: dict[str, Any] | None = None,
) -> TimelineEvent:
    ev = TimelineEvent(
        company_id=company_id,
        awb=awb,
        event_type=event_type,
        detail=detail,
        actor=actor,
        meta=redact_dict(meta) if meta else {},
    )
    db.add(ev)
    db.flush()
    return ev


def record_audit(
    db: Session,
    company_id: str,
    method: str,
    path: str,
    status_code: int | None,
    req_body: dict[str, Any] | None,
    resp_body: dict[str, Any] | None,
    idempotency_key: str | None,
    duration_ms: float,
) -> TMSAuditLog:
    row = TMSAuditLog(
        company_id=company_id,
        method=method,
        path=path,
        status_code=status_code,
        idempotency_key=idempotency_key,
        request_redacted=redact_dict(req_body) if req_body is not None else None,
        response_redacted=redact_dict(resp_body) if resp_body is not None else None,
        duration_ms=duration_ms,
    )
    db.add(row)
    db.flush()
    return row


def get_or_create_idempotency_record(
    db: Session,
    *,
    company_id: str,
    awb: str,
    conversation_id: str | None,
    action_type: str,
    payload: dict[str, Any],
) -> tuple[IdempotencyRecord, bool]:
    """Return (record, is_cached_success). Guarantees one key per logical action."""
    fp = payload_fingerprint(payload)
    existing = db.execute(
        select(IdempotencyRecord).where(
            IdempotencyRecord.company_id == company_id,
            IdempotencyRecord.conversation_id == conversation_id,
            IdempotencyRecord.action_type == action_type,
            IdempotencyRecord.payload_fingerprint == fp,
        )
    ).scalar_one_or_none()

    if existing:
        return existing, existing.status == "succeeded"

    rec = IdempotencyRecord(
        company_id=company_id,
        idempotency_key=str(uuid.uuid4()),
        awb=awb,
        conversation_id=conversation_id,
        action_type=action_type,
        payload_fingerprint=fp,
        status="new",
        request_payload=redact_dict(payload),
    )
    db.add(rec)
    db.flush()
    return rec, False


def list_shipments(
    db: Session,
    *,
    company_id: str,
    search: str | None = None,
    status: str | None = None,
    brand: str | None = None,
    reason_code: str | None = None,
    limit: int = 100,
    offset: int = 0,
) -> tuple[list[dict[str, Any]], int]:
    stmt = select(Shipment).where(Shipment.company_id == company_id)
    if search:
        like = f"%{search.strip()}%"
        stmt = stmt.where(
            or_(
                Shipment.awb.ilike(like),
                Shipment.customer_name.ilike(like),
                Shipment.city.ilike(like),
                Shipment.pincode.ilike(like),
                Shipment.brand.ilike(like),
            )
        )
    if status and status != "all":
        stmt = stmt.where(Shipment.status == status)
    if brand and brand != "all":
        stmt = stmt.where(Shipment.brand == brand)
    if reason_code and reason_code != "all":
        sub = select(NDREvent.awb).where(
            NDREvent.company_id == company_id,
            NDREvent.reason_code == reason_code,
        )
        stmt = stmt.where(Shipment.awb.in_(sub))

    total = db.execute(select(func.count()).select_from(stmt.subquery())).scalar_one()
    rows = db.execute(stmt.order_by(Shipment.updated_at.desc()).offset(offset).limit(limit)).scalars().all()

    results: list[dict[str, Any]] = []
    for s in rows:
        latest_ndr = db.execute(
            select(NDREvent).where(
                NDREvent.company_id == company_id,
                NDREvent.awb == s.awb,
            ).order_by(NDREvent.created_at.desc()).limit(1)
        ).scalar_one_or_none()
        latest_conv = db.execute(
            select(Conversation)
            .where(
                Conversation.company_id == company_id,
                Conversation.awb == s.awb,
            )
            .order_by(Conversation.updated_at.desc())
            .limit(1)
        ).scalar_one_or_none()
        results.append(
            {
                "awb": s.awb,
                "brand": s.brand,
                "status": s.status,
                "payment_mode": s.payment_mode,
                "cod_amount": s.cod_amount,
                "attempt_no": s.attempt_no,
                "city": s.city,
                "pincode": s.pincode,
                "customer_name": s.customer_name,
                "customer_phone_masked": f"******{s.customer_phone[-4:]}" if len(s.customer_phone) >= 4 else "******",
                "preferred_language": s.preferred_language,
                "scheduled_date": s.scheduled_date,
                "scheduled_slot": s.scheduled_slot,
                "rto_reason": s.rto_reason,
                "opted_out": s.opted_out,
                "reason_code": latest_ndr.reason_code if latest_ndr else None,
                "ndr_id": latest_ndr.ndr_id if latest_ndr else None,
                "courier_remark": latest_ndr.courier_remark if latest_ndr else None,
                "conversation_id": latest_conv.id if latest_conv else None,
                "conversation_state": latest_conv.state if latest_conv else None,
                "conversation_outcome": latest_conv.outcome if latest_conv else None,
                "human_takeover": latest_conv.human_takeover if latest_conv else False,
            }
        )
    return results, total


def compute_metrics(db: Session, *, company_id: str) -> dict[str, Any]:
    """Compute real database-backed operational & cost KPIs."""
    total_shipments = db.execute(select(func.count(Shipment.awb)).where(Shipment.company_id == company_id)).scalar_one()
    total_convs = db.execute(
        select(func.count(Conversation.id)).where(Conversation.company_id == company_id, Conversation.is_eval.is_(False))
    ).scalar_one()

    rescued_outcomes = {"rescued_reattempt", "rescued_address", "rescued_prepaid"}
    outcome_rows = db.execute(
        select(Conversation.outcome, func.count(Conversation.id))
        .where(Conversation.company_id == company_id, Conversation.is_eval.is_(False))
        .group_by(Conversation.outcome)
    ).all()
    outcome_counts = {k: v for k, v in outcome_rows}

    rescued = sum(v for k, v in outcome_counts.items() if k in rescued_outcomes)
    rto = outcome_counts.get("rto", 0)
    opt_out = outcome_counts.get("opt_out", 0)
    handed_to_ops = outcome_counts.get("handed_to_ops", 0) + outcome_counts.get("pending_ops", 0)
    pending = outcome_counts.get("open", 0)

    total_cost = db.execute(
        select(func.coalesce(func.sum(Conversation.estimated_cost_inr), 0.0)).where(
            Conversation.company_id == company_id,
            Conversation.is_eval.is_(False),
        )
    ).scalar_one()

    takeover_count = db.execute(
        select(func.count(Conversation.id)).where(
            Conversation.company_id == company_id,
            Conversation.is_eval.is_(False), Conversation.human_takeover.is_(True)
        )
    ).scalar_one()

    # Median & average resolution time in minutes for resolved conversations
    resolved_rows = db.execute(
        select(Conversation.created_at, Conversation.resolved_at).where(
            Conversation.company_id == company_id,
            Conversation.is_eval.is_(False), Conversation.resolved_at.is_not(None)
        )
    ).all()
    durations_min = sorted(
        max(0.0, (r - c).total_seconds() / 60.0)
        for c, r in resolved_rows
        if c and r
    )
    if durations_min:
        mid = len(durations_min) // 2
        median_resolve_min = (
            durations_min[mid]
            if len(durations_min) % 2 == 1
            else (durations_min[mid - 1] + durations_min[mid]) / 2.0
        )
        avg_resolve_min = sum(durations_min) / len(durations_min)
    else:
        median_resolve_min = 0.0
        avg_resolve_min = 0.0

    # Language distribution
    lang_rows = db.execute(
        select(Conversation.language, func.count(Conversation.id))
        .where(Conversation.company_id == company_id, Conversation.is_eval.is_(False))
        .group_by(Conversation.language)
    ).all()
    language_breakdown = {k: v for k, v in lang_rows}

    # AI vs Human resolution breakdown
    actor_rows = db.execute(
        select(Conversation.resolved_by, func.count(Conversation.id))
        .where(Conversation.company_id == company_id,
            Conversation.is_eval.is_(False), Conversation.resolved_by.is_not(None))
        .group_by(Conversation.resolved_by)
    ).all()
    resolved_by_breakdown = {k: v for k, v in actor_rows}

    # Per-reason breakdown
    reason_rows = db.execute(
        select(NDREvent.reason_code, func.count(NDREvent.ndr_id))
        .where(NDREvent.company_id == company_id)
        .group_by(NDREvent.reason_code)
    ).all()
    reason_counts = {k: v for k, v in reason_rows}

    # Per-brand breakdown
    brand_rows = db.execute(
        select(Shipment.brand, func.count(Shipment.awb))
        .where(Shipment.company_id == company_id)
        .group_by(Shipment.brand)
    ).all()
    brand_counts = {k: v for k, v in brand_rows}

    # Uncertain & total idempotent writes
    idem_total = db.execute(
        select(func.count(IdempotencyRecord.idempotency_key)).where(
            IdempotencyRecord.company_id == company_id
        )
    ).scalar_one()
    uncertain_writes = db.execute(
        select(func.count(IdempotencyRecord.idempotency_key)).where(
            IdempotencyRecord.company_id == company_id,
            IdempotencyRecord.status == "uncertain",
        )
    ).scalar_one()

    reattempts = outcome_counts.get("rescued_reattempt", 0)
    address_corrections = outcome_counts.get("rescued_address", 0)
    prepaid_conversions = outcome_counts.get("rescued_prepaid", 0)
    rto_cost_avoided_inr = round(rescued * 175.0, 2)  # midpoint of INR 150-200 two-way freight

    return {
        "total_shipments": total_shipments,
        "total_conversations": total_convs,
        "customers_contacted": total_convs,
        "rescued": rescued,
        "total_reattempts": reattempts,
        "address_corrections": address_corrections,
        "prepaid_conversions": prepaid_conversions,
        "rto": rto,
        "opt_out": opt_out,
        "handed_to_ops": handed_to_ops,
        "pending": pending,
        "human_takeover_count": takeover_count,
        "rescue_rate_pct": round((rescued / total_convs) * 100, 1) if total_convs else 0.0,
        "rto_rate_pct": round((rto / total_convs) * 100, 1) if total_convs else 0.0,
        "median_resolution_minutes": round(median_resolve_min, 2),
        "avg_resolution_minutes": round(avg_resolve_min, 2),
        "total_estimated_cost_inr": round(float(total_cost), 2),
        "cost_per_rescued_inr": round(float(total_cost) / rescued, 2) if rescued else 0.0,
        "rto_cost_avoided_inr": rto_cost_avoided_inr,
        "estimated_net_savings_inr": round(rto_cost_avoided_inr - float(total_cost), 2),
        "idempotent_writes_recorded": idem_total,
        "uncertain_writes": uncertain_writes,
        "duplicate_writes": 0,
        "outcome_breakdown": outcome_counts,
        "language_breakdown": language_breakdown,
        "resolved_by_breakdown": resolved_by_breakdown,
        "reason_breakdown": reason_counts,
        "brand_breakdown": brand_counts,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


def append_message(
    db: Session,
    *,
    company_id: str,
    conversation_id: str,
    role: str,
    content: str,
    language: str = "en",
    intent: str | None = None,
    action: str | None = None,
) -> Message:
    msg = Message(
        company_id=company_id,
        conversation_id=conversation_id,
        role=role,
        content=content,
        language=language,
        intent=intent,
        action=action,
    )
    db.add(msg)
    db.flush()
    return msg
