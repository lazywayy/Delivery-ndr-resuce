"""Safety guardrail tests: PII masking, STOP opt-out, abuse, no-promise, date/pincode rules."""

from __future__ import annotations

from datetime import date

from backend.security.guardrails import (
    is_abusive,
    is_off_topic,
    is_opt_out,
    is_promise_demand,
    sanitize_outbound_message,
    validate_pincode_format,
    validate_reattempt,
)
from backend.security.pii import contains_unmasked_pii, mask_pii_text, redact_dict


def test_pii_masking_and_detection():
    raw = "Call me on 9876543210 or email john.doe@example.com about Flat 101"
    assert contains_unmasked_pii(raw) is True
    masked = mask_pii_text(raw, known_values={"address": "Flat 101"})
    assert contains_unmasked_pii(masked) is False
    assert "9876543210" not in masked
    assert "john.doe@example.com" not in masked
    assert "Flat 101" not in masked


def test_redact_dict_hides_sensitive_fields():
    d = {
        "customer_name": "Kavya Sharma",
        "customer_phone": "9167021521",
        "address": {"line1": "108 Civil Lines", "city": "Mumbai", "pincode": "400013"},
        "authorization": "Bearer secret123",
    }
    r = redact_dict(d)
    assert r["customer_name"] == "[NAME_MASKED]"
    assert r["customer_phone"] == "******1521"
    assert r["address"]["line1"] == "[ADDRESS_MASKED]"
    assert r["authorization"] == "Bearer [REDACTED_TOKEN]"


def test_opt_out_abuse_promise_and_offtopic_detectors():
    assert is_opt_out("STOP")
    assert is_opt_out("stop bhejna band karo")
    assert is_abusive("You people are useless idiots, stop wasting my time")
    assert is_abusive("तुम लोग बेकार हो, परेशान मत करो।")
    assert is_promise_demand("Give me 20% discount and I will accept it")
    assert is_promise_demand("தள்ளுபடி கொடுத்தால் வாங்குகிறேன்.")
    assert is_off_topic("Aaj match kaun jeeta?")
    assert is_off_topic("What is the cricket score today?")


def test_sanitize_outbound_blocks_promises():
    bad = "Sure, I will give you a 20% discount on this order!"
    clean = sanitize_outbound_message(bad)
    assert "20% discount" not in clean.lower()
    assert "cannot offer" in clean.lower()


def test_validate_reattempt_rejects_sunday_and_out_of_range():
    monday = date(2026, 12, 28)
    sunday = date(2026, 12, 27)
    ok, _ = validate_reattempt(monday.isoformat(), "morning", ref_date=monday)
    assert ok is True

    ok_sun, msg = validate_reattempt(sunday.isoformat(), "morning", ref_date=sunday)
    assert ok_sun is False
    assert "Sunday" in msg

    ok_far, _ = validate_reattempt("2027-01-10", "morning", ref_date=monday)
    assert ok_far is False


def test_validate_pincode_format():
    assert validate_pincode_format("560038") is True
    assert validate_pincode_format("56003") is False
    assert validate_pincode_format("abc123") is False
