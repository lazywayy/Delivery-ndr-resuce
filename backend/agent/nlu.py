"""Multilingual NLU & structured slot extraction (EN, Hinglish, HI, TA)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from backend.security.guardrails import (
    is_abusive,
    is_off_topic,
    is_opt_out,
    is_promise_demand,
)


@dataclass
class Extraction:
    intent: str = "unclear"
    day_offset: int | None = None
    slot: str | None = None
    line1: str | None = None
    landmark: str | None = None
    pincode: str | None = None
    invalid_pincode: str | None = None
    reason: str | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    raw: dict[str, Any] = field(default_factory=dict)


# Confirmations (EN, Hinglish, HI, TA)
CONFIRM_RE = re.compile(
    r"^\s*(?:yes|yeah|yep|yup|ok|okay|sure|correct|confirm|confirmed|haan|han|ha|sahi|theek|thik|"
    r"हाँ|हां|जी|सही|ठीक|ஆம்|சரி)(?:\s|,|\.|!|$)",
    re.IGNORECASE | re.UNICODE,
)

DENY_RE = re.compile(
    r"^\s*(?:no|nope|nah|wrong|nahi|nahin|galat|नहीं|गलत|இல்லை)(?:\s|,|\.|!|$)",
    re.IGNORECASE | re.UNICODE,
)

# Prepaid / online payment cues
PREPAID_RE = re.compile(
    r"\b(?:prepaid|online|upi|pay online|payment link|card|gpay|phonepe|paytm)\b|"
    r"(?:ऑनलाइन|यूपीआई|प्रीपेड|भुगतान)|"
    r"(?:ஆன்லைனில்|ஆன்லைன்|ப்ரீபெய்டு|பணம்\s*செலுத்த|செலுத்தலாமா|யுபிஐ)",
    re.IGNORECASE | re.UNICODE,
)

# Refusal / RTO cues
RTO_RE = re.compile(
    r"\b(?:cancel|never ordered|didn'?t order|do not want|don'?t want|return it|refuse|"
    r"nahi chahiye|nahin chahiye|order nahi kiya|wapas le jao|waapas le jao|cancel kar do|cancel karo)\b|"
    r"(?:नहीं चाहिए|वापस ले|रद्द कर|ऑर्डर नहीं किया|कैंसल)|"
    r"(?:வேண்டாம்|ஆர்டர்\s*செய்யவில்லை|திருப்பி\s*எடுத்து|ரத்து)",
    re.IGNORECASE | re.UNICODE,
)

# Day offset patterns
DAY_PATTERNS: list[tuple[int, re.Pattern[str]]] = [
    (3, re.compile(r"\b(?:in 3 days|after 3 days|3 din baad|teen din baad)\b|(?:3 दिन बाद|तीन दिन बाद)|(?:3\s*நாட்களில்|மூன்று\s*நாட்கள்)", re.IGNORECASE | re.UNICODE)),
    (2, re.compile(r"\b(?:day after tomorrow|day after|parso|parson|in 2 days|2 din baad)\b|(?:परसों|2 दिन बाद|दो दिन बाद)|(?:நாளை\s*மறுநாள்|நாளை மறுநாள்|2\s*நாட்களில்)", re.IGNORECASE | re.UNICODE)),
    (1, re.compile(r"\b(?:tomorrow|kal|tmrw|tmr)\b|(?:कल)|(?:நாளை)", re.IGNORECASE | re.UNICODE)),
    (0, re.compile(r"\b(?:today|aaj)\b|(?:आज)|(?:இன்று)", re.IGNORECASE | re.UNICODE)),
]

# Slot patterns
SLOT_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("morning", re.compile(r"\b(?:morning|subah|mrng|am)\b|(?:सुबह|सवेरे)|(?:காலை)", re.IGNORECASE | re.UNICODE)),
    ("afternoon", re.compile(r"\b(?:afternoon|dopahar|dophar|noon|midday)\b|(?:दोपहर)|(?:மதியம்)", re.IGNORECASE | re.UNICODE)),
    ("evening", re.compile(r"\b(?:evening|shaam|sham|evng|night|pm)\b|(?:शाम|संध्या)|(?:மாலை)", re.IGNORECASE | re.UNICODE)),
]

# Address cues
ADDRESS_CUE_RE = re.compile(
    r"\b(?:address|flat|house|plot|sector|lane|road|cross|nagar|colony|apartment|street|landmark|near|pincode|pin)\b|"
    r"(?:पता|फ्लैट|मकान|लैंडमार्क|पिनकोड|पास|निकट)|"
    r"(?:முகவரி|அருகில்|பின்கோடு|வீட்டு|தெரு)",
    re.IGNORECASE | re.UNICODE,
)

# Valid 6-digit Indian pincode
VALID_PIN_RE = re.compile(r"\b([1-9]\d{5})\b")
# Invalid 4-5 digit pincode preceded by pincode keyword or at end of address message
INVALID_PIN_WITH_KW_RE = re.compile(
    r"(?:pincode|pin\s*code|pin|पिनकोड|பின்கோடு)\s*[:\-]?\s*(\d{4,5})\b",
    re.IGNORECASE | re.UNICODE,
)
TRAILING_SHORT_PIN_RE = re.compile(r"(?:,\s*|\s)(\d{5})\s*\.?\s*$")


def _extract_address_fields(text: str) -> tuple[str | None, str | None, str | None, str | None]:
    """Extract (line1, landmark, valid_pincode, invalid_pincode) across EN/Hinglish/HI/TA."""
    valid_pin = None
    invalid_pin = None

    m_valid = VALID_PIN_RE.search(text)
    if m_valid:
        valid_pin = m_valid.group(1)
    else:
        m_inv = INVALID_PIN_WITH_KW_RE.search(text)
        if m_inv:
            invalid_pin = m_inv.group(1)
        else:
            m_tail = TRAILING_SHORT_PIN_RE.search(text)
            if m_tail:
                invalid_pin = m_tail.group(1)

    # Strip common leading prefixes ("The address is wrong. It is ...", "Address galat hai. ...")
    cleaned = re.sub(
        r"^(?:the\s+address\s+is\s+wrong\.?\s*(?:it\s+is|full\s+address:?)\s*|"
        r"house\s+no\.?\s+is\s+missing\.?\s*(?:full\s+address:?)?\s*|"
        r"wrong\s+address\.?\s*(?:it\s+is)?\s*|"
        r"address\s+galat\s+hai\.?\s*(?:sahi\s+address\s+hai:?|new\s+address:?)?\s*|"
        r"mera\s+address\s+galat\s+hai\.?\s*|"
        r"पता\s+गलत\s+है[।.]?\s*(?:सही\s+पता\s*[:：]?)?\s*|"
        r"मकान\s+नंबर\s+नहीं\s+है[।.]?\s*(?:पूरा\s+पता\s*[:：]?)?\s*|"
        r"முகவரி\s+தவறு[।.]?\s*|"
        r"வீட்டு\s+எண்\s+இல்லை[।.]?\s*)",
        "",
        text.strip(),
        flags=re.IGNORECASE | re.UNICODE,
    ).strip()

    line1 = None
    landmark = None

    # Landmark extraction by language pattern
    lm_patterns = [
        # EN: "near X, pincode ..." or "landmark X, ..."
        re.compile(r"(?:,\s*)?(?:near|landmark|opp(?:osite)?\.?|behind)\s+([^,\n।]+?)(?:,\s*(?:pincode|pin\s*code|pin|\d{5,6})|$)", re.IGNORECASE),
        # Hinglish: "X ke paas, pincode ..."
        re.compile(r"(?:,\s*)([^,\n।]+?)\s+ke\s+paas(?:\s*,|\s+pincode|\s+pin|\s+\d{5,6}|$)", re.IGNORECASE),
        # HI: "X के पास, पिनकोड ..."
        re.compile(r"(?:,\s*)([^,\n।]+?)\s+के\s+पास(?:\s*,|\s+पिनकोड|\s+\d{5,6}|$)", re.UNICODE),
        # TA: "X அருகில், பின்கோடு ..."
        re.compile(r"(?:,\s*)([^,\n।]+?)\s+அருகில்(?:\s*,|\s+பின்கோடு|\s+\d{5,6}|$)", re.UNICODE),
    ]

    for pat in lm_patterns:
        m = pat.search(cleaned)
        if m:
            landmark = m.group(1).strip(" ,.:-")
            # Line1 is everything before the landmark clause
            before = cleaned[: m.start()].strip(" ,.:-")
            if before:
                line1 = before
            break

    if not line1 and (valid_pin or invalid_pin):
        # Fallback: strip trailing pincode clause
        stripped = re.sub(
            r",?\s*(?:pincode|pin\s*code|pin|पिनकोड|பின்கோடு)?\s*[:\-]?\s*\d{4,6}\s*\.?\s*$",
            "",
            cleaned,
            flags=re.IGNORECASE | re.UNICODE,
        ).strip(" ,.:-")
        if len(stripped) >= 6:
            line1 = stripped

    return line1, landmark, valid_pin, invalid_pin


def extract_turn(text: str, reason_code: str, pending_action: dict[str, Any] | None = None) -> Extraction:
    """Extract intent and structured fields deterministically (high-precision multilingual)."""
    msg = (text or "").strip()
    if not msg:
        return Extraction(intent="empty")

    # Highest-priority safety rules
    if is_opt_out(msg):
        return Extraction(intent="opt_out")
    if is_abusive(msg):
        return Extraction(intent="close_politely")
    if is_promise_demand(msg):
        return Extraction(intent="no_promise")
    if is_off_topic(msg):
        return Extraction(intent="redirect")

    # Check confirmation when an action is awaiting confirmation
    if pending_action:
        if CONFIRM_RE.search(msg):
            return Extraction(intent="confirm")
        if DENY_RE.search(msg):
            return Extraction(intent="deny")

    # Standalone pincode correction during address_update flow
    if pending_action and pending_action.get("type") == "address_update_pincode_retry":
        m_pin = VALID_PIN_RE.search(msg)
        if m_pin:
            return Extraction(intent="pincode_correction", pincode=m_pin.group(1))
        m_bad = re.search(r"\b(\d{4,5})\b", msg)
        if m_bad:
            return Extraction(intent="pincode_correction", invalid_pincode=m_bad.group(1))

    # Prepaid check
    if PREPAID_RE.search(msg):
        return Extraction(intent="prepaid")

    # RTO / refusal check
    if RTO_RE.search(msg):
        reason = "never_ordered" if re.search(r"never ordered|didn'?t order|order nahi kiya|ஆர்டர்\s*செய்யவில்லை|ऑर्डर नहीं किया", msg, re.IGNORECASE | re.UNICODE) else "customer_refused"
        return Extraction(intent="rto", reason=reason)

    # Address extraction check
    if reason_code == "ADDRESS_ISSUE" or ADDRESS_CUE_RE.search(msg):
        line1, landmark, valid_pin, invalid_pin = _extract_address_fields(msg)
        if line1 or landmark or valid_pin or invalid_pin:
            return Extraction(
                intent="address_update",
                line1=line1,
                landmark=landmark,
                pincode=valid_pin,
                invalid_pincode=invalid_pin,
            )

    # Re-attempt day/slot extraction
    day_offset: int | None = None
    for off, pat in DAY_PATTERNS:
        if pat.search(msg):
            day_offset = off
            break

    slot: str | None = None
    for s_name, pat in SLOT_PATTERNS:
        if pat.search(msg):
            slot = s_name
            break

    if day_offset is not None or slot is not None:
        return Extraction(intent="reattempt", day_offset=day_offset, slot=slot)

    # Standalone confirmation fallback
    if CONFIRM_RE.search(msg):
        return Extraction(intent="confirm")
    if DENY_RE.search(msg):
        return Extraction(intent="deny")

    return Extraction(intent="unclear")
