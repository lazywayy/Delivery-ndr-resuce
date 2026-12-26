"""Reusable HTTPX client for the Dellivery TMS Sandbox API.

Supports all verified endpoints from docs/tms_api_reference.md:
- GET  /v1/ndr?status=open|closed&page=1&per_page=50 (pagination via next_page)
- GET  /v1/shipments/{awb}
- POST /v1/shipments/{awb}/reattempt
- POST /v1/shipments/{awb}/address
- POST /v1/shipments/{awb}/payment-mode
- POST /v1/shipments/{awb}/rto
- POST /v1/shipments/{awb}/opt-out
- GET  /v1/pincodes/{pincode}
- POST /v1/webhooks
- POST /v1/sandbox/ndr

Reliability features:
- Sliding-window rate limit (default 25 req/min < 30 req/min API limit)
- Exponential backoff with jitter for 5xx / timeouts / network errors
- Retry-After respect for 429
- Persistent Idempotency-Key reuse on uncertain writes
- Automatic PII redaction on all audit log callbacks
- Clean local_sandbox fallback when TMS_API_KEY is not configured
"""

from __future__ import annotations

import logging
import time
import uuid
from typing import Any, Callable

import httpx

from backend.config import Settings, get_settings
from backend.integrations.retry import RollingWindowRateLimiter, compute_backoff_seconds
from backend.security.guardrails import validate_pincode_format
from backend.security.pii import redact_dict

logger = logging.getLogger(__name__)

# Known pilot-pack cities' valid pincode prefixes (used only in local_sandbox mode)
KNOWN_SERVICEABLE_PREFIXES = (
    "110",  # Delhi
    "122",  # Gurugram
    "226",  # Lucknow
    "302",  # Jaipur
    "400",  # Mumbai
    "411",  # Pune
    "500",  # Hyderabad
    "560",  # Bengaluru
    "600",  # Chennai
    "641",  # Coimbatore
    "800",  # Patna
)


class TMSError(Exception):
    """Base error for TMS client failures."""


class TMSAuthError(TMSError):
    """401/403 authentication or authorization failure (never retried)."""


class TMSValidationError(TMSError):
    """400/422 validation error (never retried)."""


class TMSRateLimitError(TMSError):
    """429 persisted past retry budget."""


class TMSUnavailableError(TMSError):
    """5xx or timeout persisted past retry budget."""


AuditCallback = Callable[[str, str, int | None, dict[str, Any] | None, dict[str, Any] | None, str | None, float], None]


class TMSClient:
    """Thread-safe HTTPX client wrapping Dellivery TMS API with full safety guarantees."""

    def __init__(
        self,
        settings: Settings | None = None,
        http_client: httpx.Client | None = None,
        rate_limiter: RollingWindowRateLimiter | None = None,
        audit_callback: AuditCallback | None = None,
        force_live: bool = False,
    ) -> None:
        self.settings = settings or get_settings()
        self.base_url = self.settings.tms_base_url.rstrip("/")
        self.api_key = self.settings.tms_api_key
        self.max_retries = self.settings.tms_max_retries
        self.timeout = self.settings.tms_timeout_seconds
        self.live_mode = force_live or self.settings.is_live_tms
        self.rate_limiter = rate_limiter or RollingWindowRateLimiter(
            max_calls=self.settings.tms_rate_limit_per_min,
            window_seconds=60.0,
        )
        self.audit_callback = audit_callback
        self._client = http_client or httpx.Client(
            base_url=self.base_url,
            timeout=self.timeout,
        )
        self._shipment_cache: dict[str, tuple[float, dict[str, Any]]] = {}

    def close(self) -> None:
        self._client.close()

    def _headers(self, idempotency_key: str | None = None) -> dict[str, str]:
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
        }
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        return headers

    def _emit_audit(
        self,
        method: str,
        path: str,
        status_code: int | None,
        req_body: dict[str, Any] | None,
        resp_body: dict[str, Any] | None,
        idempotency_key: str | None,
        duration_ms: float,
    ) -> None:
        if self.audit_callback:
            try:
                self.audit_callback(
                    method,
                    path,
                    status_code,
                    redact_dict(req_body) if req_body is not None else None,
                    redact_dict(resp_body) if resp_body is not None else None,
                    idempotency_key,
                    duration_ms,
                )
            except Exception as exc:  # pragma: no cover - defensive logging
                logger.warning("Failed to record TMS audit log: %s", exc)

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        last_exc: Exception | None = None
        for attempt in range(1, self.max_retries + 1):
            self.rate_limiter.acquire()
            start = time.monotonic()
            try:
                response = self._client.request(
                    method=method,
                    url=path,
                    params=params,
                    json=json_body,
                    headers=self._headers(idempotency_key),
                )
                duration_ms = (time.monotonic() - start) * 1000.0
                try:
                    parsed: dict[str, Any] = response.json()
                except ValueError:
                    parsed = {"raw": response.text[:500]}

                self._emit_audit(
                    method, path, response.status_code, json_body, parsed, idempotency_key, duration_ms
                )

                if response.status_code in (401, 403):
                    raise TMSAuthError(f"TMS auth failed ({response.status_code}) on {method} {path}")
                if response.status_code in (400, 422):
                    raise TMSValidationError(
                        f"TMS validation error ({response.status_code}) on {method} {path}: {parsed}"
                    )
                if response.status_code == 429:
                    if attempt == self.max_retries:
                        raise TMSRateLimitError(f"TMS 429 exhausted after {attempt} attempts on {path}")
                    delay = compute_backoff_seconds(
                        attempt, retry_after=response.headers.get("Retry-After")
                    )
                    logger.warning("TMS 429 on %s %s; retrying in %.2fs (attempt %d)", method, path, delay, attempt)
                    time.sleep(delay)
                    continue
                if response.status_code >= 500:
                    if attempt == self.max_retries:
                        raise TMSUnavailableError(
                            f"TMS {response.status_code} exhausted after {attempt} attempts on {path}"
                        )
                    delay = compute_backoff_seconds(attempt)
                    logger.warning(
                        "TMS %d on %s %s; retrying in %.2fs with key=%s (attempt %d)",
                        response.status_code, method, path, delay, idempotency_key, attempt,
                    )
                    time.sleep(delay)
                    continue

                response.raise_for_status()
                return parsed

            except (httpx.TimeoutException, httpx.NetworkError) as exc:
                duration_ms = (time.monotonic() - start) * 1000.0
                self._emit_audit(method, path, None, json_body, {"error": str(exc)}, idempotency_key, duration_ms)
                last_exc = exc
                if attempt == self.max_retries:
                    raise TMSUnavailableError(
                        f"TMS network/timeout exhausted after {attempt} attempts on {method} {path}: {exc}"
                    ) from exc
                delay = compute_backoff_seconds(attempt)
                logger.warning(
                    "TMS timeout/network error on %s %s; retrying in %.2fs with key=%s (attempt %d)",
                    method, path, delay, idempotency_key, attempt,
                )
                time.sleep(delay)

        raise TMSUnavailableError(f"TMS request failed: {last_exc}")

    # ── Read endpoints ────────────────────────────────────────────────────────

    def list_ndr_page(
        self,
        *,
        status: str = "open",
        page: int = 1,
        per_page: int = 50,
        awb: str | None = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"page": page, "per_page": per_page}
        if status:
            params["status"] = status
        if awb:
            params["awb"] = awb
        return self._request("GET", "/v1/ndr", params=params)

    def list_all_ndrs(self, *, status: str = "open", per_page: int = 50, max_pages: int = 50) -> list[dict[str, Any]]:
        """Traverse all pages following `next_page` until null."""
        items: list[dict[str, Any]] = []
        page: int | None = 1
        seen_pages = 0
        while page is not None and seen_pages < max_pages:
            resp = self.list_ndr_page(status=status, page=page, per_page=per_page)
            batch = resp.get("data") or resp.get("items") or []
            items.extend(batch)
            seen_pages += 1
            next_page = resp.get("next_page")
            page = int(next_page) if isinstance(next_page, int) and next_page > 0 else None
        return items

    def get_shipment(self, awb: str, *, use_cache: bool = True) -> dict[str, Any]:
        now = time.monotonic()
        if use_cache and awb in self._shipment_cache:
            ts, cached = self._shipment_cache[awb]
            if now - ts < self.settings.shipment_cache_ttl_seconds:
                return cached
        data = self._request("GET", f"/v1/shipments/{awb}")
        self._shipment_cache[awb] = (now, data)
        return data

    def check_pincode(self, pincode: str) -> dict[str, Any]:
        pin = (pincode or "").strip()
        if not validate_pincode_format(pin):
            return {"pincode": pin, "serviceable": False, "reason": "INVALID_FORMAT"}
        if not self.live_mode:
            serviceable = pin.startswith(KNOWN_SERVICEABLE_PREFIXES) or (len(pin) == 6 and pin[0] in "12345678")
            return {
                "pincode": pin,
                "serviceable": serviceable,
                "cod_available": serviceable,
                "source": "local_sandbox",
            }
        return self._request("GET", f"/v1/pincodes/{pin}")

    # ── Write endpoints (all idempotent) ──────────────────────────────────────

    def schedule_reattempt(
        self,
        awb: str,
        *,
        date: str,
        slot: str,
        note: str = "",
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        key = idempotency_key or str(uuid.uuid4())
        payload = {"date": date, "slot": slot, "note": note}
        if not self.live_mode:
            self._emit_audit(
                "POST", f"/v1/shipments/{awb}/reattempt", 200, payload,
                {"status": "scheduled", "awb": awb, "date": date, "slot": slot, "mode": "local_sandbox"},
                key, 0.5,
            )
            return {"status": "scheduled", "awb": awb, "date": date, "slot": slot, "idempotency_key": key, "mode": "local_sandbox"}
        self._shipment_cache.pop(awb, None)
        return self._request("POST", f"/v1/shipments/{awb}/reattempt", json_body=payload, idempotency_key=key)

    def update_address(
        self,
        awb: str,
        *,
        line1: str,
        landmark: str,
        city: str,
        pincode: str,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        key = idempotency_key or str(uuid.uuid4())
        payload = {"line1": line1, "landmark": landmark, "city": city, "pincode": pincode}
        if not self.live_mode:
            self._emit_audit(
                "POST", f"/v1/shipments/{awb}/address", 200, payload,
                {"status": "address_updated", "awb": awb, "pincode": pincode, "mode": "local_sandbox"},
                key, 0.5,
            )
            return {"status": "address_updated", "awb": awb, "pincode": pincode, "idempotency_key": key, "mode": "local_sandbox"}
        self._shipment_cache.pop(awb, None)
        return self._request("POST", f"/v1/shipments/{awb}/address", json_body=payload, idempotency_key=key)

    def switch_to_prepaid(
        self,
        awb: str,
        *,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        key = idempotency_key or str(uuid.uuid4())
        payload = {"mode": "prepaid"}
        if not self.live_mode:
            self._emit_audit(
                "POST", f"/v1/shipments/{awb}/payment-mode", 200, payload,
                {"status": "prepaid_link_sent", "awb": awb, "mode": "local_sandbox"},
                key, 0.5,
            )
            return {"status": "prepaid_link_sent", "awb": awb, "payment_mode": "prepaid", "idempotency_key": key, "mode": "local_sandbox"}
        self._shipment_cache.pop(awb, None)
        return self._request("POST", f"/v1/shipments/{awb}/payment-mode", json_body=payload, idempotency_key=key)

    def mark_rto(
        self,
        awb: str,
        *,
        reason: str = "customer_refused",
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        key = idempotency_key or str(uuid.uuid4())
        payload = {"reason": reason}
        if not self.live_mode:
            self._emit_audit(
                "POST", f"/v1/shipments/{awb}/rto", 200, payload,
                {"status": "rto", "awb": awb, "reason": reason, "mode": "local_sandbox"},
                key, 0.5,
            )
            return {"status": "rto", "awb": awb, "reason": reason, "idempotency_key": key, "mode": "local_sandbox"}
        self._shipment_cache.pop(awb, None)
        return self._request("POST", f"/v1/shipments/{awb}/rto", json_body=payload, idempotency_key=key)

    def opt_out(
        self,
        awb: str,
        *,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        key = idempotency_key or str(uuid.uuid4())
        payload: dict[str, Any] = {}
        if not self.live_mode:
            self._emit_audit(
                "POST", f"/v1/shipments/{awb}/opt-out", 200, payload,
                {"status": "opted_out", "awb": awb, "mode": "local_sandbox"},
                key, 0.5,
            )
            return {"status": "opted_out", "awb": awb, "idempotency_key": key, "mode": "local_sandbox"}
        self._shipment_cache.pop(awb, None)
        return self._request("POST", f"/v1/shipments/{awb}/opt-out", json_body=payload, idempotency_key=key)

    def register_webhook(self, url: str) -> dict[str, Any]:
        return self._request("POST", "/v1/webhooks", json_body={"url": url})

    def create_sandbox_ndr(self, reason_code: str, language: str | None, customer_name: str) -> dict[str, Any]:
        return self._request(
            "POST",
            "/v1/sandbox/ndr",
            json_body={
                "reason_code": reason_code,
                "language": language,
                "customer_name": customer_name,
            },
        )
