"""Read-only database seeder loading pilot_pack/ndr_events.jsonl into SQLite/PostgreSQL.

Never modifies any file inside pilot_pack/.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.config import get_settings
from backend.db.models import Company, NDREvent, Shipment, TimelineEvent
from backend.db.tenants import DEV_COMPANY_ID, DEV_COMPANY_NAME, DEV_COMPANY_SLUG

logger = logging.getLogger(__name__)


def seed_from_pilot_pack(db: Session, *, max_events: int | None = None) -> int:
    """Seed shipments and NDR events idempotently from pilot_pack/ndr_events.jsonl."""
    company = db.get(Company, DEV_COMPANY_ID)
    if company is None:
        company = Company(
            id=DEV_COMPANY_ID,
            slug=DEV_COMPANY_SLUG,
            name=DEV_COMPANY_NAME,
            is_active=True,
        )
        db.add(company)
        db.flush()

    existing = db.execute(
        select(func.count(NDREvent.ndr_id)).where(
            NDREvent.company_id == DEV_COMPANY_ID
        )
    ).scalar_one()
    if existing > 0:
        logger.info(
            "Development workspace already contains %d NDR events; skipping seed.",
            existing,
        )
        return 0

    settings = get_settings()
    ndr_path = Path(settings.pilot_pack_dir) / "ndr_events.jsonl"
    if not ndr_path.exists():
        logger.warning("Pilot pack file not found at %s; skipping seed.", ndr_path)
        return 0

    inserted = 0
    with ndr_path.open("r", encoding="utf-8") as fh:
        for line in fh:
            if max_events is not None and inserted >= max_events:
                break
            line = line.strip()
            if not line:
                continue
            raw = json.loads(line)
            awb = raw["awb"]
            ndr_id = raw["ndr_id"]
            customer = raw.get("customer") or {}
            address = raw.get("address") or {}

            shipment = db.execute(
                select(Shipment).where(
                    Shipment.company_id == DEV_COMPANY_ID,
                    Shipment.awb == awb,
                )
            ).scalar_one_or_none()
            if shipment is None:
                shipment = Shipment(
                        company_id=DEV_COMPANY_ID,
                        awb=awb,
                        brand=raw.get("brand", "Unknown"),
                        status="ndr_open",
                        payment_mode=raw.get("payment_mode", "COD"),
                        cod_amount=int(raw.get("cod_amount") or 0),
                        attempt_no=int(raw.get("attempt_no") or 1),
                        customer_name=customer.get("name", ""),
                        customer_phone=customer.get("phone", ""),
                        preferred_language=customer.get("preferred_language"),
                        address_line1=address.get("line1", ""),
                        address_landmark=address.get("landmark", "") or "",
                        city=address.get("city", ""),
                        pincode=str(address.get("pincode", "")),
                        items=raw.get("items") or [],
                    )
                db.add(shipment)
                db.flush()

            existing_ndr = db.execute(
                select(NDREvent).where(
                    NDREvent.company_id == DEV_COMPANY_ID,
                    NDREvent.ndr_id == ndr_id,
                )
            ).scalar_one_or_none()

            if existing_ndr is None:
                db.add(
                    NDREvent(
                        company_id=DEV_COMPANY_ID,
                        ndr_id=ndr_id,
                        awb=awb,
                        reason_code=raw["reason_code"],
                        courier_remark=raw.get("courier_remark", ""),
                        attempt_no=int(raw.get("attempt_no") or 1),
                        attempted_at=raw.get("attempted_at", ""),
                        status="open",
                        source="pilot_pack",
                    )
                )
                db.add(
                    TimelineEvent(
                        company_id=DEV_COMPANY_ID,
                        awb=awb,
                        event_type="ndr_created",
                        detail=f"{raw['reason_code']}: {raw.get('courier_remark', '')}".strip(),
                        actor="tms",
                        meta={"ndr_id": ndr_id, "attempt_no": raw.get("attempt_no", 1)},
                    )
                )
                inserted += 1

    db.commit()
    logger.info("Seeded %d NDR events from pilot_pack/ndr_events.jsonl (read-only).", inserted)
    return inserted
