"""PII detection, masking, redaction, and in-memory tenant credential isolation.

Legal requirement: No customer phone numbers, emails, raw street addresses,
or TMS API keys may appear in third-party LLM prompts, plaintext DB rows, or logs.
"""

from __future__ import annotations

import copy
import hashlib
import re
import threading
from typing import Any

# Indian phone numbers (+91 optional, 10 digits starting with 6-9)
PHONE_RE = re.compile(r"(?:\+?91[\s\-]?)?[6-9]\d{9}\b")
EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")
BEARER_RE = re.compile(r"(Bearer\s+)[A-Za-z0-9\-._~+/]+=*", re.IGNORECASE)
PINCODE_RE = re.compile(r"\b[1-9]\d{5}\b")
API_KEY_RE = re.compile(r"(tms_api_key[\"']?\s*[:=]\s*[\"']?)([^\"'\s,}]+)", re.IGNORECASE)

SENSITIVE_KEYS = {
    "phone",
    "customer_phone",
    "mobile",
    "email",
    "customer_name",
    "line1",
    "address_line1",
    "landmark",
    "street",
    "tms_api_key",
    "api_key",
    "authorization",
    "x-operator-key",
}


def mask_phone(value: str) -> str:
    digits = re.sub(r"\D", "", value)
    if len(digits) >= 4:
        return f"******{digits[-4:]}"
    return "[PHONE_MASKED]"


def mask_pii_text(
    text: str,
    known_values: dict[str, str] | None = None,
    *,
    mask_pincode: bool = False,
) -> str:
    """Mask PII occurrences in free text before LLM calls or logging."""
    if not text:
        return text

    masked = BEARER_RE.sub(r"\1[REDACTED_TOKEN]", text)
    masked = API_KEY_RE.sub(r"\1[REDACTED_KEY]", masked)
    masked = EMAIL_RE.sub("[EMAIL_MASKED]", masked)
    masked = PHONE_RE.sub("[PHONE_MASKED]", masked)
    if mask_pincode:
        masked = PINCODE_RE.sub("[PINCODE_MASKED]", masked)

    if known_values:
        for label, raw in known_values.items():
            if raw and len(raw.strip()) >= 3:
                masked = re.sub(
                    re.escape(raw.strip()),
                    f"[{label.upper()}_MASKED]",
                    masked,
                    flags=re.IGNORECASE,
                )
    return masked


def redact_dict(data: Any, *, mask_pincode: bool = False) -> Any:
    """Recursively redact sensitive keys and PII strings inside dicts/lists."""
    if isinstance(data, dict):
        result: dict[str, Any] = {}
        for k, v in data.items():
            kl = str(k).lower()
            if kl in {"phone", "customer_phone", "mobile"} and isinstance(v, str):
                result[k] = mask_phone(v)
            elif kl in {"line1", "address_line1", "street", "landmark"} and isinstance(v, str):
                result[k] = "[ADDRESS_MASKED]"
            elif kl in {"customer_name"} and isinstance(v, str):
                result[k] = "[NAME_MASKED]"
            elif kl == "name" and isinstance(v, str) and len(v.split()) >= 2:
                result[k] = "[NAME_MASKED]"
            elif kl == "pincode" and mask_pincode:
                result[k] = "[PINCODE_MASKED]"
            elif kl in {"authorization", "tms_api_key", "api_key", "x-operator-key"} and isinstance(v, str):
                result[k] = "[REDACTED_TOKEN]" if kl != "authorization" else "Bearer [REDACTED_TOKEN]"
            elif kl == "address" and isinstance(v, dict):
                result[k] = {
                    ak: (
                        "[ADDRESS_MASKED]"
                        if ak in {"line1", "landmark"}
                        else ("[PINCODE_MASKED]" if (ak == "pincode" and mask_pincode) else redact_dict(av, mask_pincode=mask_pincode))
                    )
                    for ak, av in v.items()
                }
            else:
                result[k] = redact_dict(v, mask_pincode=mask_pincode)
        return result
    if isinstance(data, list):
        return [redact_dict(item, mask_pincode=mask_pincode) for item in data]
    if isinstance(data, str):
        return mask_pii_text(data, mask_pincode=mask_pincode)
    return copy.deepcopy(data)


def contains_unmasked_pii(text: str) -> bool:
    """Used by safety tests and eval harness to verify zero PII leakage."""
    if not text:
        return False
    return bool(PHONE_RE.search(text) or EMAIL_RE.search(text))


def fingerprint_api_key(api_key: str) -> str:
    """Return a non-reversible short hash for tenant scoping in logs/DB."""
    return hashlib.sha256((api_key or "").encode("utf-8")).hexdigest()[:16]


class TenantKeyVault:
    """Thread-safe in-memory vault scoping evaluator-supplied TMS keys to a single conversation.

    Keys are never written to SQLite/PostgreSQL or application logs.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._keys: dict[str, str] = {}

    def set_key(self, conversation_id: str, api_key: str) -> str:
        clean = (api_key or "").strip()
        if not clean:
            return ""
        with self._lock:
            self._keys[conversation_id] = clean
        return fingerprint_api_key(clean)

    def set_key_if_absent(self, conversation_id: str, api_key: str) -> str | None:
        """Store a key only if this conversation has no key already."""
        clean = (api_key or "").strip()
        if not clean:
            return None
        with self._lock:
            if conversation_id in self._keys:
                return None
            self._keys[conversation_id] = clean
        return fingerprint_api_key(clean)

    def get_key(self, conversation_id: str) -> str | None:
        with self._lock:
            return self._keys.get(conversation_id)

    def delete_key(self, conversation_id: str) -> None:
        with self._lock:
            self._keys.pop(conversation_id, None)

    def clear(self) -> None:
        with self._lock:
            self._keys.clear()


tenant_key_vault = TenantKeyVault()
