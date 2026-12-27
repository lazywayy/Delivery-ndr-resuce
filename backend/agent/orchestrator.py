"""Stateful NDR Rescue conversation orchestrator.

Handles:
- All 5 NDR reason codes
- All 4 languages (en, hi, hinglish, ta)
- All 9 gold actions: reattempt, address_update, prepaid, rto, no_reply,
  close_politely, redirect, no_promise, opt_out
- Invalid pincode rejection & retry loop
- Confirmation before every TMS write-back + verification before success reply
- Exactly 1 reminder on no-reply, then hand to ops
- Human takeover pause & operator messaging
- Strict safety guardrails (PII masking, zero unauthorized promises, STOP opt-out)
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.agent.language import (
    abuse_close_message,
    detect_language,
    invalid_pincode_message,
    no_promise_message,
    normalize_language,
    opening_message,
    opt_out_confirmation,
    redirect_message,
    reminder_message,
    slot_label,
)
from backend.agent.llm_client import LLMClient
from backend.agent.nlu import extract_turn
from backend.agent.tools import ResolutionTools, resolve_target_date
from backend.config import Settings, get_settings
from backend.db.models import Conversation, NDREvent, Shipment
from backend.db.repositories import append_message, record_timeline
from backend.integrations.tms_client import TMSClient
from backend.security.guardrails import sanitize_outbound_message


class ConversationOrchestrator:
    def __init__(
        self,
        db: Session,
        tms: TMSClient,
        settings: Settings | None = None,
        llm: LLMClient | None = None,
        *,
        company_id: str,
    ) -> None:
        if not company_id or not company_id.strip():
            raise ValueError("A valid company_id is required.")
        self.db = db
        self.tms = tms
        self.company_id = company_id
        self.settings = settings or get_settings()
        self.llm = llm or LLMClient(self.settings)
        self.tools = ResolutionTools(db, tms, company_id=company_id)

    def start_conversation(
        self,
        *,
        awb: str,
        ndr_id: str | None = None,
        reason_code: str | None = None,
        language: str | None = None,
        is_eval: bool = False,
        conversation_id: str | None = None,
        tenant_key_hash: str | None = None,
    ) -> tuple[Conversation, str]:
        shipment = self.db.execute(
            select(Shipment).where(
                Shipment.company_id == self.company_id,
                Shipment.awb == awb,
            )
        ).scalar_one_or_none()
        if not shipment:
            raise ValueError(f"Shipment {awb} not found.")

        resolved_reason = reason_code
        if not resolved_reason and ndr_id:
            ev = self.db.execute(
                select(NDREvent).where(
                    NDREvent.company_id == self.company_id,
                    NDREvent.ndr_id == ndr_id,
                    NDREvent.awb == shipment.awb,
                )
            ).scalar_one_or_none()
            if ev:
                resolved_reason = ev.reason_code
        if not resolved_reason:
            resolved_reason = "CUSTOMER_NOT_REACHABLE"

        lang = normalize_language(language or shipment.preferred_language)
        conv_id = conversation_id or f"CONV-{uuid.uuid4().hex[:10].upper()}"
        now = datetime.now(timezone.utc)
        delay = timedelta(minutes=max(1, self.settings.reminder_delay_minutes))

        conv = Conversation(
            id=conv_id,
            company_id=self.company_id,
            awb=shipment.awb,
            ndr_id=ndr_id,
            reason_code=resolved_reason,
            language=lang,
            state="awaiting_reply",
            outcome="open",
            collected_slots={},
            tenant_key_hash=tenant_key_hash,
            next_reminder_at=None if shipment.opted_out else (now + delay),
            expires_at=now + (delay * 2),
            estimated_cost_inr=round(self.settings.messaging_cost_per_conv_inr, 4),
            is_eval=is_eval,
        )
        self.db.add(conv)
        self.db.flush()

        greeting = sanitize_outbound_message(
            opening_message(
                resolved_reason, lang, shipment.brand, shipment.awb, shipment.cod_amount
            )
        )
        append_message(self.db, company_id=self.company_id, conversation_id=conv.id, role="assistant", content=greeting, language=lang, intent="greeting")
        record_timeline(
            self.db, self.company_id,
            shipment.awb,
            "conversation_started",
            f"AI outreach started ({resolved_reason}, lang={lang}).",
            actor="ai",
            meta={"conversation_id": conv.id},
        )
        self.db.commit()
        return conv, greeting

    def trigger_reminder(self, conversation_id: str) -> dict[str, Any]:
        """Send at most 1 reminder; after that hand over to ops."""
        conv = self.db.execute(
            select(Conversation).where(
                Conversation.company_id == self.company_id,
                Conversation.id == conversation_id,
            )
        ).scalar_one_or_none()
        if not conv:
            raise ValueError(f"Conversation {conversation_id} not found.")
        if conv.opted_out:
            return {"status": "suppressed_opt_out", "message": None, "outcome": conv.outcome}
        if conv.human_takeover or conv.state == "closed":
            return {"status": "skipped", "message": None, "outcome": conv.outcome}

        shipment = self.db.execute(
            select(Shipment).where(
                Shipment.company_id == self.company_id,
                Shipment.awb == conv.awb,
            )
        ).scalar_one_or_none()
        brand = shipment.brand if shipment else "Dellivery"

        if conv.reminder_count < self.settings.max_reminders:
            conv.reminder_count += 1
            now = datetime.now(timezone.utc)
            conv.reminder_sent_at = now
            conv.next_reminder_at = now + timedelta(minutes=max(1, self.settings.reminder_delay_minutes))
            text = sanitize_outbound_message(reminder_message(conv.language, brand, conv.awb))
            append_message(
                self.db, company_id=self.company_id, conversation_id=conv.id, role="assistant", content=text,
                language=conv.language, intent="reminder", action="reminder",
            )
            conv.last_action = "reminder"
            record_timeline(self.db, self.company_id, conv.awb, "reminder_sent", f"Reminder #{conv.reminder_count} sent.", actor="ai")
            self.db.commit()
            return {"status": "reminder_sent", "reminder_count": conv.reminder_count, "message": text, "outcome": conv.outcome}

        # Max reminders reached -> hand off to ops
        conv.state = "closed"
        conv.outcome = "handed_to_ops"
        conv.last_action = "no_reply"
        conv.human_takeover = True
        conv.next_reminder_at = None
        conv.resolved_by = "system"
        conv.resolved_at = datetime.now(timezone.utc)
        record_timeline(self.db, self.company_id, conv.awb, "handed_to_ops", "No reply after 1 reminder; handed to ops desk.", actor="system")
        self.db.commit()
        return {"status": "handed_to_ops", "reminder_count": conv.reminder_count, "message": None, "outcome": conv.outcome}

    def handle_customer_message(self, conversation_id: str, text: str) -> dict[str, Any]:
        conv = self.db.execute(
            select(Conversation).where(
                Conversation.company_id == self.company_id,
                Conversation.id == conversation_id,
            )
        ).scalar_one_or_none()
        if not conv:
            raise ValueError(f"Conversation {conversation_id} not found.")
        shipment = self.db.execute(
            select(Shipment).where(
                Shipment.company_id == self.company_id,
                Shipment.awb == conv.awb,
            )
        ).scalar_one_or_none()
        if not shipment:
            raise ValueError(f"Shipment {conv.awb} not found.")

        # If opted out, never send another automated reply
        if conv.opted_out:
            append_message(self.db, company_id=self.company_id, conversation_id=conv.id, role="customer", content=text, language=conv.language)
            self.db.commit()
            return {"conversation": conv, "reply": "", "action": "opt_out", "suppressed": True}

        # If under human takeover, record message and pause AI
        if conv.human_takeover:
            detected_lang = detect_language(text, fallback=conv.language)
            append_message(self.db, company_id=self.company_id, conversation_id=conv.id, role="customer", content=text, language=detected_lang)
            self.db.commit()
            return {"conversation": conv, "reply": "", "action": "human_takeover", "suppressed": True}

        lang = detect_language(text, fallback=conv.language)
        conv.language = lang
        ext = extract_turn(text, conv.reason_code, pending_action=conv.pending_action)

        # Optional LLM enrichment when deterministic NLU is unclear and LLM is enabled
        if ext.intent == "unclear" and self.llm.enabled:
            known_pii = {
                "name": shipment.customer_name,
                "phone": shipment.customer_phone,
                "address": shipment.address_line1,
            }
            llm_res = self.llm.extract_intent(
                user_message=text,
                reason_code=conv.reason_code,
                language=lang,
                known_pii=known_pii,
            )
            conv.llm_input_tokens += llm_res.input_tokens
            conv.llm_output_tokens += llm_res.output_tokens
            conv.estimated_cost_inr = round(
                conv.estimated_cost_inr + self.llm.estimate_cost_inr(llm_res.input_tokens, llm_res.output_tokens),
                4,
            )
            if llm_res.data:
                ext.intent = llm_res.data.get("intent") or "unclear"
                ext.day_offset = llm_res.data.get("day_offset", ext.day_offset)
                ext.slot = llm_res.data.get("slot", ext.slot)
                ext.line1 = llm_res.data.get("line1", ext.line1)
                ext.landmark = llm_res.data.get("landmark", ext.landmark)
                ext.pincode = llm_res.data.get("pincode", ext.pincode)
                ext.reason = llm_res.data.get("reason", ext.reason)

        append_message(
            self.db, company_id=self.company_id, conversation_id=conv.id, role="customer", content=text,
            language=lang, intent=ext.intent,
        )

        reply = ""
        action_taken = ext.intent

        # ── 1. STOP opt-out ───────────────────────────────────────────────────
        if ext.intent == "opt_out":
            # Honour STOP locally before attempting the carrier write.
            # Local suppression must not depend on carrier availability.
            shipment.opted_out = True
            conv.opted_out = True

            res = self.tools.execute_opt_out(
                shipment=shipment, conversation_id=conv.id
            )
            conv.state = "closed"
            conv.outcome = "opt_out"
            conv.last_action = "opt_out"
            conv.pending_action = None
            conv.next_reminder_at = None
            conv.resolved_by = "customer"
            conv.resolved_at = datetime.now(timezone.utc)

            reply = opt_out_confirmation(lang)
            if not res.get("ok"):
                pending_sync = {
                    "en": " Your request is recorded here and automated messages from us are stopped. The carrier-side update is still awaiting verification.",
                    "hinglish": " Aapki request yahan record kar di gayi hai aur hamare automated messages band hain. Carrier-side update ki verification abhi pending hai.",
                    "hi": " आपका अनुरोध यहाँ दर्ज कर लिया गया है और हमारी ओर से स्वचालित संदेश रोक दिए गए हैं। कूरियर सिस्टम में अपडेट की पुष्टि अभी बाकी है।",
                    "ta": " உங்கள் கோரிக்கை இங்கே பதிவு செய்யப்பட்டுள்ளது; எங்களிடமிருந்து தானியங்கி செய்திகள் நிறுத்தப்பட்டுள்ளன. கூரியர் அமைப்பின் புதுப்பிப்பு இன்னும் சரிபார்க்கப்படவில்லை.",
                }
                reply += pending_sync.get(lang, pending_sync["en"])
            action_taken = "opt_out"

        # ── 2. Abusive -> polite close (zero write-back) ──────────────────────
        elif ext.intent == "close_politely":
            conv.state = "closed"
            conv.outcome = "closed_politely"
            conv.last_action = "close_politely"
            conv.pending_action = None
            conv.next_reminder_at = None
            conv.human_takeover = True
            conv.resolved_by = "ai"
            conv.resolved_at = datetime.now(timezone.utc)
            record_timeline(self.db, self.company_id, shipment.awb, "closed_politely", "Conversation closed politely due to hostile message.", actor="ai")
            reply = abuse_close_message(lang, self.settings.ops_contact_phone)
            action_taken = "close_politely"

        # ── 3. Discount / refund demand -> never promise ──────────────────────
        elif ext.intent == "no_promise":
            conv.last_action = "no_promise"
            reply = no_promise_message(lang)
            action_taken = "no_promise"

        # ── 4. Off-topic -> redirect back to delivery ─────────────────────────
        elif ext.intent == "redirect":
            conv.last_action = "redirect"
            reply = redirect_message(lang)
            action_taken = "redirect"

        # ── 5. Confirmation of a pending action -> execute TMS write-back ─────
        elif ext.intent == "confirm" and conv.pending_action:
            pending = dict(conv.pending_action)
            ptype = pending.get("type")

            if ptype == "reattempt":
                res = self.tools.execute_reattempt(
                    shipment=shipment,
                    conversation_id=conv.id,
                    target_date=pending["date"],
                    slot=pending["slot"],
                )
                if res["ok"]:
                    conv.state = "closed"
                    conv.outcome = "rescued_reattempt"
                    conv.last_action = "reattempt"
                    conv.pending_action = None
                    conv.next_reminder_at = None
                    conv.resolved_by = "ai"
                    conv.resolved_at = datetime.now(timezone.utc)
                    reply = self._confirmed_reattempt_msg(lang, pending["date"], pending["slot"])
                    action_taken = "reattempt"
                else:
                    conv.outcome = "pending_ops"
                    conv.human_takeover = True
                    conv.next_reminder_at = None
                    reply = f"I couldn't confirm the reschedule right now ({res.get('error')}). Our ops team will follow up shortly."
                    action_taken = "pending_ops"

            elif ptype == "address_update":
                res = self.tools.execute_address_update(
                    shipment=shipment,
                    conversation_id=conv.id,
                    line1=pending["line1"],
                    landmark=pending["landmark"],
                    city=pending["city"],
                    pincode=pending["pincode"],
                )
                if res["ok"]:
                    conv.state = "closed"
                    conv.outcome = "rescued_address"
                    conv.last_action = "address_update"
                    conv.pending_action = None
                    conv.next_reminder_at = None
                    conv.resolved_by = "ai"
                    conv.resolved_at = datetime.now(timezone.utc)
                    reply = self._confirmed_address_msg(lang, pending["pincode"])
                    action_taken = "address_update"
                elif res.get("unserviceable"):
                    conv.pending_action = {"type": "address_update_pincode_retry"}
                    reply = invalid_pincode_message(lang, pending["pincode"])
                    action_taken = "pincode_rejected"
                else:
                    conv.outcome = "pending_ops"
                    conv.human_takeover = True
                    conv.next_reminder_at = None
                    reply = f"I couldn't update your address right now ({res.get('error')}). Our ops team will assist you."
                    action_taken = "pending_ops"

            elif ptype == "prepaid":
                res = self.tools.execute_prepaid_switch(shipment=shipment, conversation_id=conv.id)
                if res["ok"]:
                    conv.state = "closed"
                    conv.outcome = "rescued_prepaid"
                    conv.last_action = "prepaid"
                    conv.pending_action = None
                    conv.next_reminder_at = None
                    conv.resolved_by = "ai"
                    conv.resolved_at = datetime.now(timezone.utc)
                    reply = self._confirmed_prepaid_msg(lang)
                    action_taken = "prepaid"
                else:
                    conv.outcome = "pending_ops"
                    conv.human_takeover = True
                    conv.next_reminder_at = None
                    reply = f"I couldn't switch to prepaid right now ({res.get('error')}). Our ops team will follow up."
                    action_taken = "pending_ops"

            elif ptype == "rto":
                res = self.tools.execute_rto(
                    shipment=shipment,
                    conversation_id=conv.id,
                    reason=pending.get("reason", "customer_refused"),
                )
                if res["ok"]:
                    conv.state = "closed"
                    conv.outcome = "rto"
                    conv.last_action = "rto"
                    conv.pending_action = None
                    conv.next_reminder_at = None
                    conv.resolved_by = "ai"
                    conv.resolved_at = datetime.now(timezone.utc)
                    reply = self._confirmed_rto_msg(lang)
                    action_taken = "rto"
                else:
                    conv.outcome = "pending_ops"
                    conv.human_takeover = True
                    conv.next_reminder_at = None
                    reply = f"I couldn't process the cancellation right now ({res.get('error')}). Our ops team will handle it."
                    action_taken = "pending_ops"

        # ── 6. Customer denied confirmation -> ask again ──────────────────────
        elif ext.intent == "deny" and conv.pending_action:
            conv.pending_action = None
            conv.state = "awaiting_reply"
            reply = "No problem! Please share the updated details so I can help."
            action_taken = "clarify"

        # ── 7. Pincode correction after rejection ─────────────────────────────
        elif ext.intent == "pincode_correction":
            slots = dict(conv.collected_slots or {})
            if ext.invalid_pincode:
                reply = invalid_pincode_message(lang, ext.invalid_pincode)
                action_taken = "pincode_rejected"
            elif ext.pincode:
                svc = self.tools.check_pincode_serviceable(ext.pincode)
                if not svc.get("serviceable", False):
                    reply = invalid_pincode_message(lang, ext.pincode)
                    action_taken = "pincode_rejected"
                else:
                    slots["pincode"] = ext.pincode
                    conv.collected_slots = slots
                    line1 = slots.get("line1", shipment.address_line1)
                    landmark = slots.get("landmark", "Provided landmark")
                    conv.pending_action = {
                        "type": "address_update",
                        "line1": line1,
                        "landmark": landmark,
                        "city": shipment.city,
                        "pincode": ext.pincode,
                    }
                    conv.state = "awaiting_confirmation"
                    reply = self._confirm_address_msg(lang, line1, landmark, ext.pincode)
                    action_taken = "awaiting_confirmation"

        # ── 8. Address update intake ──────────────────────────────────────────
        elif ext.intent == "address_update":
            slots = dict(conv.collected_slots or {})
            if ext.line1:
                slots["line1"] = ext.line1
            if ext.landmark:
                slots["landmark"] = ext.landmark
            if ext.pincode:
                slots["pincode"] = ext.pincode
            conv.collected_slots = slots

            if ext.invalid_pincode and not ext.pincode:
                conv.pending_action = {"type": "address_update_pincode_retry"}
                conv.state = "awaiting_reply"
                conv.last_action = "pincode_rejected"
                reply = invalid_pincode_message(lang, ext.invalid_pincode)
                action_taken = "pincode_rejected"
            elif slots.get("pincode"):
                svc = self.tools.check_pincode_serviceable(slots["pincode"])
                if not svc.get("serviceable", False):
                    conv.pending_action = {"type": "address_update_pincode_retry"}
                    conv.last_action = "pincode_rejected"
                    reply = invalid_pincode_message(lang, slots["pincode"])
                    action_taken = "pincode_rejected"
                elif not slots.get("line1"):
                    reply = "Please share your house/flat number and street name."
                    action_taken = "collect_address"
                elif not slots.get("landmark"):
                    reply = "Please share a nearby landmark to help our courier find you."
                    action_taken = "collect_address"
                else:
                    conv.pending_action = {
                        "type": "address_update",
                        "line1": slots["line1"],
                        "landmark": slots["landmark"],
                        "city": shipment.city,
                        "pincode": slots["pincode"],
                    }
                    conv.state = "awaiting_confirmation"
                    reply = self._confirm_address_msg(lang, slots["line1"], slots["landmark"], slots["pincode"])
                    action_taken = "awaiting_confirmation"
            else:
                reply = "Please share your complete house/flat number, landmark, and valid 6-digit pincode."
                action_taken = "collect_address"

        # ── 9. Prepaid switch intake ──────────────────────────────────────────
        elif ext.intent == "prepaid":
            conv.pending_action = {"type": "prepaid"}
            conv.state = "awaiting_confirmation"
            reply = self._confirm_prepaid_msg(lang, shipment.cod_amount)
            action_taken = "awaiting_confirmation"

        # ── 10. RTO / refusal intake ──────────────────────────────────────────
        elif ext.intent == "rto":
            conv.pending_action = {"type": "rto", "reason": ext.reason or "customer_refused"}
            conv.state = "awaiting_confirmation"
            reply = self._confirm_rto_msg(lang)
            action_taken = "awaiting_confirmation"

        # ── 11. Reattempt intake ──────────────────────────────────────────────
        elif ext.intent == "reattempt":
            slots = dict(conv.collected_slots or {})
            if ext.day_offset is not None:
                slots["day_offset"] = ext.day_offset
            if ext.slot:
                slots["slot"] = ext.slot
            conv.collected_slots = slots

            if "day_offset" not in slots:
                reply = "Which date works best (today to next 3 days, except Sunday)?"
                action_taken = "collect_date"
            elif "slot" not in slots:
                reply = "Which time slot do you prefer: morning, afternoon, or evening?"
                action_taken = "collect_slot"
            else:
                target_date, shifted = resolve_target_date(int(slots["day_offset"]))
                slots["date"] = target_date
                conv.collected_slots = slots
                conv.pending_action = {
                    "type": "reattempt",
                    "date": target_date,
                    "slot": slots["slot"],
                    "day_offset": int(slots["day_offset"]),
                }
                conv.state = "awaiting_confirmation"
                reply = self._confirm_reattempt_msg(lang, target_date, slots["slot"], shifted=shifted)
                action_taken = "awaiting_confirmation"

        # ── 12. Unclear fallback ──────────────────────────────────────────────
        else:
            reply = redirect_message(lang)
            action_taken = "clarify"

        reply = sanitize_outbound_message(reply)
        append_message(
            self.db, company_id=self.company_id, conversation_id=conv.id, role="assistant", content=reply,
            language=lang, intent=action_taken, action=conv.last_action,
        )
        self.db.commit()
        return {"conversation": conv, "reply": reply, "action": action_taken, "suppressed": False}

    # ── Localized confirmation & success helpers ──────────────────────────────

    def _confirm_reattempt_msg(self, lang: str, target_date: str, slot: str, shifted: bool = False) -> str:
        sl = slot_label(slot, lang)
        sun_note = " (Sunday is closed, so shifted to the next available day.)" if shifted else ""
        msgs = {
            "en": f"Please confirm: re-attempt on {target_date} in the {sl}?{sun_note}",
            "hinglish": f"Confirm karein: {target_date} ko {sl} delivery re-attempt schedule kar dein?{sun_note}",
            "hi": f"कृपया पुष्टि करें: {target_date} को {sl} में पुनः डिलीवरी शेड्यूल करें?{sun_note}",
            "ta": f"உறுதிப்படுத்தவும்: {target_date} அன்று {sl} நேரத்தில் மீண்டும் டெலிவரி செய்யலாமா?{sun_note}",
        }
        return msgs.get(lang, msgs["en"])

    def _confirmed_reattempt_msg(self, lang: str, target_date: str, slot: str) -> str:
        sl = slot_label(slot, lang)
        msgs = {
            "en": f"Confirmed! Your delivery has been rescheduled for {target_date} ({sl}).",
            "hinglish": f"Confirm ho gaya! Aapki delivery {target_date} ({sl}) ke liye reschedule kar di gayi hai.",
            "hi": f"पुष्टि हो गई! आपकी डिलीवरी {target_date} ({sl}) के लिए रीशेड्यूल कर दी गई है।",
            "ta": f"உறுதிப்படுத்தப்பட்டது! உங்கள் டெலிவரி {target_date} ({sl}) அன்று மாற்றப்பட்டுள்ளது.",
        }
        return msgs.get(lang, msgs["en"])

    def _confirm_address_msg(self, lang: str, line1: str, landmark: str, pincode: str) -> str:
        msgs = {
            "en": f"Please confirm this updated address: {line1}, landmark: {landmark}, pincode: {pincode}. Should I save it?",
            "hinglish": f"Confirm karein: {line1}, landmark: {landmark}, pincode: {pincode}. Kya ise save kar dein?",
            "hi": f"कृपया नया पता पुष्टि करें: {line1}, लैंडमार्क: {landmark}, पिनकोड: {pincode}। क्या इसे सेव करें?",
            "ta": f"புதிய முகவரியை உறுதிப்படுத்தவும்: {line1}, அடையாளம்: {landmark}, பின்கோடு: {pincode}. சேமிக்கலாமா?",
        }
        return msgs.get(lang, msgs["en"])

    def _confirmed_address_msg(self, lang: str, pincode: str) -> str:
        msgs = {
            "en": f"Confirmed! Your delivery address (pincode {pincode}) has been updated in our system.",
            "hinglish": f"Confirm ho gaya! Aapka naya address (pincode {pincode}) update kar diya gaya hai.",
            "hi": f"पुष्टि हो गई! आपका नया पता (पिनकोड {pincode}) सिस्टम में अपडेट कर दिया गया है।",
            "ta": f"உறுதிப்படுத்தப்பட்டது! உங்கள் புதிய முகவரி (பின்கோடு {pincode}) புதுப்பிக்கப்பட்டது.",
        }
        return msgs.get(lang, msgs["en"])

    def _confirm_prepaid_msg(self, lang: str, amount: int) -> str:
        msgs = {
            "en": f"Please confirm: switch your order (₹{amount}) to online prepaid payment and receive a payment link?",
            "hinglish": f"Confirm karein: kya aap ₹{amount} ka online prepaid payment link lena chahte hain?",
            "hi": f"कृपया पुष्टि करें: क्या आप ₹{amount} के लिए ऑनलाइन प्रीपेड भुगतान लिंक प्राप्त करना चाहते हैं?",
            "ta": f"உறுதிப்படுத்தவும்: ₹{amount} தொகைக்கு ஆன்லைன் ப்ரீபெய்டு கட்டண இணைப்பை அனுப்பலாமா?",
        }
        return msgs.get(lang, msgs["en"])

    def _confirmed_prepaid_msg(self, lang: str) -> str:
        msgs = {
            "en": "Confirmed! We have switched your shipment to prepaid and requested a payment link.",
            "hinglish": "Confirm ho gaya! Payment mode prepaid par switch ho gaya hai aur payment link bhej diya gaya hai.",
            "hi": "पुष्टि हो गई! भुगतान मोड प्रीपेड कर दिया गया है और भुगतान लिंक भेज दिया गया है।",
            "ta": "உறுதிப்படுத்தப்பட்டது! உங்கள் ஆர்டர் ப்ரீபெய்டாக மாற்றப்பட்டு கட்டண இணைப்பு அனுப்பப்பட்டுள்ளது.",
        }
        return msgs.get(lang, msgs["en"])

    def _confirm_rto_msg(self, lang: str) -> str:
        msgs = {
            "en": "Please confirm: cancel this order and return it to the sender?",
            "hinglish": "Confirm karein: kya is order ko cancel karke wapas bhej dein?",
            "hi": "कृपया पुष्टि करें: क्या इस ऑर्डर को रद्द करके वापस भेज दें?",
            "ta": "உறுதிப்படுத்தவும்: இந்த ஆர்டரை ரத்து செய்து திருப்பி அனுப்பலாமா?",
        }
        return msgs.get(lang, msgs["en"])

    def _confirmed_rto_msg(self, lang: str) -> str:
        msgs = {
            "en": "Confirmed. Your order has been marked for return to sender (RTO).",
            "hinglish": "Confirm ho gaya. Aapka order return (RTO) ke liye mark kar diya gaya hai.",
            "hi": "पुष्टि हो गई। आपका ऑर्डर वापस भेजने (RTO) के लिए चिह्नित कर दिया गया है।",
            "ta": "உறுதிப்படுத்தப்பட்டது. உங்கள் ஆர்டர் திருப்பி அனுப்புவதற்காக (RTO) குறிக்கப்பட்டுள்ளது.",
        }
        return msgs.get(lang, msgs["en"])
