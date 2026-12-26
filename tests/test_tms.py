"""Unit tests for TMS client: pagination, retries, rate limiting, and idempotency."""

from __future__ import annotations

import json
import httpx
import pytest

from backend.config import Settings
from backend.integrations.retry import RollingWindowRateLimiter
from backend.integrations.tms_client import (
    TMSAuthError,
    TMSClient,
    TMSValidationError,
)


def _settings(**kwargs) -> Settings:
    return Settings(
        tms_base_url="https://tms.test",
        tms_api_key="test-key",
        tms_max_retries=3,
        tms_rate_limit_per_min=100,
        **kwargs,
    )


def test_list_all_ndrs_follows_next_page():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        page = request.url.params.get("page")
        calls.append(page)
        if page == "1":
            return httpx.Response(200, json={"data": [{"ndr_id": "N1"}], "next_page": 2})
        return httpx.Response(200, json={"data": [{"ndr_id": "N2"}], "next_page": None})

    client = TMSClient(
        settings=_settings(),
        http_client=httpx.Client(base_url="https://tms.test", transport=httpx.MockTransport(handler)),
        force_live=True,
    )
    items = client.list_all_ndrs(status="open", per_page=1)
    assert [i["ndr_id"] for i in items] == ["N1", "N2"]
    assert calls == ["1", "2"]


def test_retry_500_reuses_same_idempotency_key():
    seen_keys = []
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        seen_keys.append(request.headers.get("Idempotency-Key"))
        if attempts < 3:
            return httpx.Response(500, json={"error": "boom"})
        return httpx.Response(200, json={"status": "scheduled"})

    client = TMSClient(
        settings=_settings(),
        http_client=httpx.Client(base_url="https://tms.test", transport=httpx.MockTransport(handler)),
        force_live=True,
    )
    # Monkeypatch sleep to keep test instant
    import backend.integrations.tms_client as mod
    orig_sleep = mod.time.sleep
    mod.time.sleep = lambda _s: None
    try:
        res = client.schedule_reattempt(
            "DLV123", date="2026-12-28", slot="morning", idempotency_key="fixed-key-1"
        )
    finally:
        mod.time.sleep = orig_sleep

    assert res["status"] == "scheduled"
    assert attempts == 3
    assert seen_keys == ["fixed-key-1", "fixed-key-1", "fixed-key-1"]


def test_429_respects_retry_after():
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(429, headers={"Retry-After": "1"}, json={"error": "rate_limit"})
        return httpx.Response(200, json={"ok": True})

    client = TMSClient(
        settings=_settings(),
        http_client=httpx.Client(base_url="https://tms.test", transport=httpx.MockTransport(handler)),
        force_live=True,
    )
    slept = []
    import backend.integrations.tms_client as mod
    orig_sleep = mod.time.sleep
    mod.time.sleep = lambda s: slept.append(s)
    try:
        res = client.list_ndr_page()
    finally:
        mod.time.sleep = orig_sleep

    assert res["ok"] is True
    assert slept == [1.0]


def test_auth_and_validation_errors_do_not_retry():
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if "auth" in str(request.url):
            return httpx.Response(401, json={"error": "unauthorized"})
        return httpx.Response(400, json={"error": "bad"})

    client = TMSClient(
        settings=_settings(),
        http_client=httpx.Client(base_url="https://tms.test", transport=httpx.MockTransport(handler)),
        force_live=True,
    )
    with pytest.raises(TMSAuthError):
        client.get_shipment("auth-fail")
    assert calls == 1

    with pytest.raises(TMSValidationError):
        client.get_shipment("bad-req")
    assert calls == 2


def test_audit_callback_redacts_pii():
    recorded = []

    def audit(method, path, status_code, req_body, resp_body, idem_key, duration_ms):
        recorded.append({"req": req_body, "resp": resp_body})

    client = TMSClient(settings=Settings(tms_api_key=""), audit_callback=audit)
    client.update_address("DLV1", line1="Flat 101 Secret St", landmark="SBI", city="Mumbai", pincode="400013")
    assert recorded
    assert recorded[0]["req"]["line1"] == "[ADDRESS_MASKED]"
    assert "Secret St" not in json.dumps(recorded[0])


def test_rate_limiter_window_allows_configured_calls():
    rl = RollingWindowRateLimiter(max_calls=3, window_seconds=1.0)
    waits = [rl.acquire() for _ in range(3)]
    assert all(w == 0.0 for w in waits)
