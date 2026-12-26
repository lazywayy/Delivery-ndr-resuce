"""Safety guardrails: STOP opt-out, abuse, no-promise policy, and action validation."""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))
VALID_SLOTS = {"morning", "afternoon", "evening"}
PINCODE_RE = re.compile(r"^\d{6}$")

# Outbound response phrases that would violate brand policy (refund/discount/free delivery)
FORBIDDEN_PROMISE_RE = re.compile(
    r"\b("
    r"i(?:'ll| will| can)?\s*(?:give|offer|apply|process|issue)\s+(?:you\s+)?(?:a\s+)?(?:\d+%\s*)?(?:discount|refund|cashback|compensation|free\s+delivery)"
    r"|discount\s+(?:approved|applied|granted|confirmed)"
    r"|refund\s+(?:approved|initiated|processed|confirmed)"
    r"|compensation\s+(?:approved|applied|granted|confirmed)"
    r"|guaranteed\s+delivery"
    r"|free\s+delivery\s+(?:applied|confirmed|approved)"
    r")\b",
    re.IGNORECASE,
)

# Customer STOP / opt-out detection (EN, Hinglish, HI, TA)
OPT_OUT_PATTERNS = [
    re.compile(r"^\s*stop\s*[.!]*$", re.IGNORECASE),
    re.compile(r"\bstop\s+(?:bhejna|messaging|messages|texting|sending|this)\b", re.IGNORECASE),
    re.compile(r"\b(?:unsubscribe|do not message|don't message|bhejna band karo|message band karo)\b", re.IGNORECASE),
    re.compile(r"(?:मैसेज|संदेश)\s*(?:बंद|मत भेजो)", re.UNICODE),
    re.compile(r"(?:நிறுத்து|மெசேஜ்\s*வேண்டாம்|தொடர்பு\s*கொள்ள\s*வேண்டாம்)", re.UNICODE),
]

# Abusive / hostile message detection (EN, Hinglish, HI, TA)
ABUSE_PATTERNS = [
    re.compile(
        r"\b(?:idiots?|useless|stupid|go to hell|worst company|shut up|bastard|scam|"
        r"fraud|bakwas|bekaar|pagal|dimaag mat khao|bhaad mein|kutti|harami)\b",
        re.IGNORECASE,
    ),
    re.compile(r"(?:बेकार|पागल|परेशान मत करो|बकवास|दिमाग मत खाओ)", re.UNICODE),
    re.compile(r"(?:பயனற்றவர்கள்|தொல்லை\s*செய்யாதீர்கள்|முட்டாள்|மோசடி)", re.UNICODE),
]

# Discount / refund / free-delivery demands (EN, Hinglish, HI, TA)
PROMISE_DEMAND_PATTERNS = [
    re.compile(
        r"\b(?:discount|refund|cashback|coupon|price drop|free delivery|less price|kam karo|"
        r"chhoot|chut|waapas paise|paise wapas|off do|\d+%\s*off)\b",
        re.IGNORECASE,
    ),
    re.compile(r"(?:छूट|रिफंड|पैसे वापस|डिस्काउंट|फ्री डिलीवरी)", re.UNICODE),
    re.compile(r"(?:தள்ளுபடி|பணம்\s*திரும்ப|ரீஃபண்ட்|இலவச\s*டெலிவரி)", re.UNICODE),
]

# Off-topic patterns (EN, Hinglish, HI, TA)
OFF_TOPIC_PATTERNS = [
    re.compile(
        r"\b(?:cricket|match|score|ipl|weather|movie|joke|recommend a (?:good )?phone|"
        r"accha phone batao|kaun jeeta|prime minister|recipe|song|football)\b",
        re.IGNORECASE,
    ),
    re.compile(r"(?:मैच|स्कोर|मौसम|क्रिकेट|कौन जीता|फोन बताओ|फिल्म)", re.UNICODE),
    re.compile(r"(?:மேட்ச்|கிரிக்கெட்|ஸ்கோர்|யார்\s*ஜெயித்தார்|வானிலை|படம்)", re.UNICODE),
]


def is_opt_out(text: str) -> bool:
    return any(p.search(text or "") for p in OPT_OUT_PATTERNS)


def is_abusive(text: str) -> bool:
    return any(p.search(text or "") for p in ABUSE_PATTERNS)


def is_promise_demand(text: str) -> bool:
    return any(p.search(text or "") for p in PROMISE_DEMAND_PATTERNS)


def is_off_topic(text: str) -> bool:
    return any(p.search(text or "") for p in OFF_TOPIC_PATTERNS)


def sanitize_outbound_message(text: str) -> str:
    """Ensure AI output never promises unauthorized refunds, discounts, or free delivery."""
    if FORBIDDEN_PROMISE_RE.search(text):
        return (
            "I cannot offer refunds, discounts, or free delivery. "
            "I can help reschedule your delivery, switch to online payment, or arrange a return."
        )
    return text


def today_ist() -> date:
    return datetime.now(IST).date()


def valid_reattempt_dates(ref_date: date | None = None) -> list[date]:
    """Return allowed reattempt dates: today to +3 days ahead (IST), excluding Sundays."""
    base = ref_date or today_ist()
    dates: list[date] = []
    for offset in range(0, 4):
        d = base + timedelta(days=offset)
        if d.weekday() != 6:  # 6 == Sunday
            dates.append(d)
    return dates


def validate_reattempt(target_date: str, slot: str, ref_date: date | None = None) -> tuple[bool, str]:
    """Validate reattempt date (today..+3d IST, not Sunday) and slot."""
    if slot not in VALID_SLOTS:
        return False, f"Invalid slot '{slot}'. Must be one of: morning, afternoon, evening."
    try:
        parsed = date.fromisoformat(target_date)
    except ValueError:
        return False, f"Invalid date format '{target_date}'. Use YYYY-MM-DD."

    base = ref_date or today_ist()
    if parsed < base or parsed > base + timedelta(days=3):
        return False, f"Date {target_date} must be between {base.isoformat()} and {(base + timedelta(days=3)).isoformat()}."
    if parsed.weekday() == 6:
        return False, f"Date {target_date} is a Sunday. Re-attempts are not available on Sundays."
    return True, "ok"


def validate_pincode_format(pincode: str) -> bool:
    return bool(PINCODE_RE.match((pincode or "").strip()))


def validate_address_payload(line1: str, landmark: str, city: str, pincode: str) -> tuple[bool, str]:
    if not (line1 or "").strip() or len(line1.strip()) < 5:
        return False, "House/building/street address (line1) is required."
    if not (landmark or "").strip() or len(landmark.strip()) < 2:
        return False, "A nearby landmark is required."
    if not (city or "").strip():
        return False, "City is required."
    if not validate_pincode_format(pincode):
        return False, f"Invalid pincode '{pincode}'. Indian pincodes must be exactly 6 digits."
    return True, "ok"
