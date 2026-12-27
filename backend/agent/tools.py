"""Validated business resolution tools with read-after-write verification and lost-response recovery."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.db.models import IdempotencyRecord, Shipment
from backend.db.repositories import (
    get_or_create_idempotency_record,
    record_timeline,
)
from backend.integrations.tms_client import TMSClient, TMSError, TMSUnavailableError
from backend.security.guardrails import (
    today_ist,
    validate_address_payload,
    validate_reattempt,
)


def resolve_target_date(day_offset: int, ref_date: date | None = None) -> tuple[str, bool]:
    """Compute IST target date for offset 0..3. Shifts Sunday to next valid day if needed."""
    base = ref_date or today_ist()
    clamped = max(0, min(3, int(day_offset)))
    target = base + timedelta(days=clamped)
    shifted = False
    if target.weekday() == 6:  # Sunday
        if clamped < 3:
            target = target + timedelta(days=1)
        else:
            target = target - timedelta(days=1)
        shifted = True
    return target.isoformat(), shifted


def _state_matches_action(remote: dict[str, Any], action_type: str, payload: dict[str, Any]) -> bool:
    """Check whether remote TMS shipment state already reflects the logical write."""
    if not isinstance(remote, dict):
        return False
    status = str(remote.get("status") or "").lower()
    if action_type == "reattempt":
        sched_date = remote.get("scheduled_date") or remote.get("reattempt_date")
        sched_slot = remote.get("scheduled_slot") or remote.get("reattempt_slot")
        if sched_date == payload.get("date") and (not sched_slot or sched_slot == payload.get("slot")):
            return True
        if status in {"rescheduled", "reattempt_scheduled"}:
            return True
        for ev in remote.get("timeline") or []:
            ev_txt = f"{ev.get('event','')} {ev.get('detail','')}".lower()
            if payload.get("date", "") in ev_txt and "reattempt" in ev_txt:
                return True
        return False
    if action_type == "address_update":
        addr = remote.get("address") or {}
        return str(addr.get("pincode") or "") == str(payload.get("pincode") or "")
    if action_type == "prepaid":
        return str(remote.get("payment_mode") or "").lower() == "prepaid"
    if action_type == "rto":
        return "rto" in status
    if action_type == "opt_out":
        return bool(remote.get("opted_out")) or "opt" in status
    return False


class ResolutionTools:
    """Executes validated, idempotent TMS write-backs with read-after-write verification."""

    def __init__(
        self, db: Session, tms: TMSClient, *, company_id: str
    ) -> None:
        if not company_id or not company_id.strip():
            raise ValueError("A valid company_id is required.")
        self.db = db
        self.tms = tms
        self.company_id = company_id

    def check_pincode_serviceable(self, pincode: str) -> dict[str, Any]:
        return self.tms.check_pincode(pincode)

    def _verify_remote_after_write(self, awb: str, action_type: str, payload: dict[str, Any]) -> bool:
        """Read-after-write verification in live TMS mode. In local_sandbox mode, DB commit is source of truth."""
        if not self.tms.live_mode:
            return True
        try:
            remote = self.tms.get_shipment(awb, use_cache=False)
            return _state_matches_action(remote, action_type, payload)
        except TMSError:
            return False

    def reconcile_uncertain_operation(self, idem: IdempotencyRecord) -> dict[str, Any]:
        """Recover an uncertain write (e.g. lost response after timeout) without duplicating."""
        if idem.company_id != self.company_id:
            raise ValueError("Idempotency record belongs to another company.")
        if not self.tms.live_mode:
            return {"status": idem.status, "reconciled": False}
        try:
            remote = self.tms.get_shipment(idem.awb, use_cache=False)
            if _state_matches_action(remote, idem.action_type, idem.request_payload or {}):
                idem.status = "succeeded"
                idem.verified = True
                idem.response_payload = {"reconciled": True, "remote_status": remote.get("status")}
                record_timeline(
                    self.db,
                    self.company_id,
                    idem.awb,
                    f"{idem.action_type}_reconciled",
                    f"Verified remote TMS state after uncertain write ({idem.idempotency_key}); no duplicate write sent.",
                    actor="system",
                    meta={"conversation_id": idem.conversation_id, "idempotency_key": idem.idempotency_key},
                )
                self.db.flush()
                return {"status": "succeeded", "reconciled": True, "duplicate_prevented": True}
        except TMSError:
            pass
        return {"status": idem.status, "reconciled": False}

    def reconcile_all_uncertain(self) -> list[dict[str, Any]]:
        rows = self.db.execute(
            select(IdempotencyRecord).where(
                IdempotencyRecord.company_id == self.company_id,
                IdempotencyRecord.status.in_(["uncertain", "pending"]),
            )
        ).scalars().all()
        results = []
        for row in rows:
            res = self.reconcile_uncertain_operation(row)
            results.append({"idempotency_key": row.idempotency_key, "awb": row.awb, **res})
        self.db.commit()
        return results

    def _run_idempotent_write(
        self,
        *,
        shipment: Shipment,
        conversation_id: str,
        action_type: str,
        payload: dict[str, Any],
        write_fn,
        on_success_fn,
        success_event_type: str,
        success_detail: str,
        actor: str = "ai",
    ) -> dict[str, Any]:
        if shipment.company_id != self.company_id:
            raise ValueError("Shipment belongs to another company.")
        if not conversation_id:
            raise ValueError("A conversation_id is required for a TMS write.")

        idem, cached = get_or_create_idempotency_record(
            self.db,
            company_id=self.company_id,
            awb=shipment.awb,
            conversation_id=conversation_id,
            action_type=action_type,
            payload=payload,
        )

        if cached and idem.response_payload:
            return {
                "ok": True,
                "cached": True,
                "verified": idem.verified,
                "result": idem.response_payload,
            }

        # A newly created record is the only state allowed to initiate a write.
        is_new = idem.status == "new"

        if not is_new:
            # A prior pending/uncertain operation may already have reached the TMS.
            # A failed or inconclusive GET is NOT proof that the write was rejected.
            if idem.status in {"pending", "uncertain"}:
                rec = self.reconcile_uncertain_operation(idem)
                if rec.get("reconciled"):
                    on_success_fn()
                    self.db.commit()
                    return {
                        "ok": True,
                        "cached": True,
                        "reconciled": True,
                        "verified": True,
                        "result": idem.response_payload,
                    }

                if idem.status in {"pending", "uncertain"}:
                    self.db.commit()
                    return {
                        "ok": False,
                        "uncertain": True,
                        "error": "The previous TMS operation is not yet verified. No duplicate write was sent.",
                        "idempotency_key": idem.idempotency_key,
                    }

            # Do not automatically reuse failed records as new writes either.
            if idem.status != "new":
                self.db.commit()
                return {
                    "ok": False,
                    "error": f"Previous operation is in state '{idem.status}'. Manual review is required.",
                    "idempotency_key": idem.idempotency_key,
                }

        # Persist pending BEFORE calling the external TMS.
        idem.status = "pending"
        self.db.commit()

        try:
            res = write_fn(idem.idempotency_key)
            verified = self._verify_remote_after_write(
                shipment.awb, action_type, payload
            )

            if not verified:
                # The TMS accepted the request, but its resulting state is not
                # confirmed. Preserve the response as evidence and never claim
                # success or apply the local success mutation.
                idem.status = "uncertain"
                idem.verified = False
                idem.response_payload = {
                    "write_response": res,
                    "verification": "remote_state_not_confirmed",
                }
                record_timeline(
                    self.db,
                    self.company_id,
                    shipment.awb,
                    "tms_write_uncertain",
                    f"TMS accepted {action_type}, but read-after-write verification did not confirm the requested state. No retry will be sent automatically.",
                    actor="system",
                    meta={
                        "conversation_id": conversation_id,
                        "idempotency_key": idem.idempotency_key,
                    },
                )
                self.db.commit()
                return {
                    "ok": False,
                    "uncertain": True,
                    "verified": False,
                    "error": "The TMS response was received, but the resulting shipment state could not be verified. Operations must review it.",
                    "idempotency_key": idem.idempotency_key,
                }

            idem.status = "succeeded"
            idem.verified = True
            idem.response_payload = res
            on_success_fn()
            record_timeline(
                self.db,
                self.company_id,
                shipment.awb,
                success_event_type,
                success_detail,
                actor=actor,
                meta={
                    "conversation_id": conversation_id,
                    "idempotency_key": idem.idempotency_key,
                    "verified": True,
                },
            )
            self.db.commit()
            return {
                "ok": True,
                "cached": False,
                "verified": True,
                "result": res,
            }

        except TMSUnavailableError as exc:
            # Timeout/lost response: reconcile, but never issue a second write
            # merely because the immediate read cannot see the requested state.
            idem.status = "uncertain"
            idem.verified = False
            idem.response_payload = {"error": str(exc)}
            self.db.flush()

            rec = self.reconcile_uncertain_operation(idem)
            if rec.get("reconciled"):
                on_success_fn()
                self.db.commit()
                return {
                    "ok": True,
                    "cached": False,
                    "reconciled": True,
                    "verified": True,
                    "result": idem.response_payload,
                }

            record_timeline(
                self.db,
                self.company_id,
                shipment.awb,
                "tms_write_uncertain",
                f"Uncertain outcome for {action_type}; queued for safe reconciliation with the same Idempotency-Key. No duplicate write will be sent.",
                actor="system",
                meta={
                    "conversation_id": conversation_id,
                    "idempotency_key": idem.idempotency_key,
                },
            )
            self.db.commit()
            return {
                "ok": False,
                "uncertain": True,
                "error": str(exc),
                "idempotency_key": idem.idempotency_key,
            }

        except TMSError as exc:
            idem.status = "failed"
            idem.verified = False
            idem.response_payload = {"error": str(exc)}
            record_timeline(
                self.db,
                self.company_id,
                shipment.awb,
                "tms_write_failed",
                f"Failed to execute {action_type}: {exc}",
                actor="system",
                meta={
                    "conversation_id": conversation_id,
                    "idempotency_key": idem.idempotency_key,
                },
            )
            self.db.commit()
            return {"ok": False, "error": str(exc)}

    def execute_reattempt(
        self,
        *,
        shipment: Shipment,
        conversation_id: str,
        target_date: str,
        slot: str,
        note: str = "Customer confirmed via NDR Rescue chat",
        actor: str = "ai",
    ) -> dict[str, Any]:
        ok, err = validate_reattempt(target_date, slot)
        if not ok:
            return {"ok": False, "error": err}
        payload = {"date": target_date, "slot": slot, "note": note}

        def _apply():
            shipment.status = "rescheduled"
            shipment.scheduled_date = target_date
            shipment.scheduled_slot = slot

        return self._run_idempotent_write(
            shipment=shipment,
            conversation_id=conversation_id,
            action_type="reattempt",
            payload=payload,
            write_fn=lambda key: self.tms.schedule_reattempt(
                shipment.awb, date=target_date, slot=slot, note=note, idempotency_key=key
            ),
            on_success_fn=_apply,
            success_event_type="reattempt_scheduled",
            success_detail=f"Re-attempt scheduled for {target_date} ({slot}).",
            actor=actor,
        )

    def execute_address_update(
        self,
        *,
        shipment: Shipment,
        conversation_id: str,
        line1: str,
        landmark: str,
        city: str,
        pincode: str,
        actor: str = "ai",
    ) -> dict[str, Any]:
        ok, err = validate_address_payload(line1, landmark, city, pincode)
        if not ok:
            return {"ok": False, "error": err}

        svc = self.check_pincode_serviceable(pincode)
        if not svc.get("serviceable", False):
            return {"ok": False, "error": f"Pincode {pincode} is not serviceable.", "unserviceable": True}

        payload = {"line1": line1, "landmark": landmark, "city": city, "pincode": pincode}

        def _apply():
            shipment.status = "address_updated"
            shipment.address_line1 = line1
            shipment.address_landmark = landmark
            shipment.pincode = pincode

        return self._run_idempotent_write(
            shipment=shipment,
            conversation_id=conversation_id,
            action_type="address_update",
            payload=payload,
            write_fn=lambda key: self.tms.update_address(
                shipment.awb, line1=line1, landmark=landmark, city=city, pincode=pincode, idempotency_key=key
            ),
            on_success_fn=_apply,
            success_event_type="address_updated",
            success_detail=f"Address updated to pincode {pincode} (landmark recorded).",
            actor=actor,
        )

    def execute_prepaid_switch(
        self,
        *,
        shipment: Shipment,
        conversation_id: str,
        actor: str = "ai",
    ) -> dict[str, Any]:
        payload = {"mode": "prepaid"}

        def _apply():
            shipment.status = "prepaid_pending"
            shipment.payment_mode = "PREPAID"

        return self._run_idempotent_write(
            shipment=shipment,
            conversation_id=conversation_id,
            action_type="prepaid",
            payload=payload,
            write_fn=lambda key: self.tms.switch_to_prepaid(shipment.awb, idempotency_key=key),
            on_success_fn=_apply,
            success_event_type="payment_mode_prepaid",
            success_detail="Switched payment mode from COD to prepaid; payment link requested via TMS.",
            actor=actor,
        )

    def execute_rto(
        self,
        *,
        shipment: Shipment,
        conversation_id: str,
        reason: str = "customer_refused",
        actor: str = "ai",
    ) -> dict[str, Any]:
        payload = {"reason": reason}

        def _apply():
            shipment.status = "rto"
            shipment.rto_reason = reason

        return self._run_idempotent_write(
            shipment=shipment,
            conversation_id=conversation_id,
            action_type="rto",
            payload=payload,
            write_fn=lambda key: self.tms.mark_rto(shipment.awb, reason=reason, idempotency_key=key),
            on_success_fn=_apply,
            success_event_type="rto_marked",
            success_detail=f"Shipment marked for Return-to-Origin (reason: {reason}).",
            actor=actor,
        )

    def execute_opt_out(
        self,
        *,
        shipment: Shipment,
        conversation_id: str,
        actor: str = "customer",
    ) -> dict[str, Any]:
        payload = {"opt_out": True}

        def _apply():
            shipment.opted_out = True

        return self._run_idempotent_write(
            shipment=shipment,
            conversation_id=conversation_id,
            action_type="opt_out",
            payload=payload,
            write_fn=lambda key: self.tms.opt_out(shipment.awb, idempotency_key=key),
            on_success_fn=_apply,
            success_event_type="customer_opted_out",
            success_detail="Customer sent STOP; opted out of further automated messages.",
            actor=actor,
        )
