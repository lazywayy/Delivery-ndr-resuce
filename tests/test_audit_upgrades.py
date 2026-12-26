"""Tests for audit upgrades: lost-response recovery, eval tms_api_key, webhooks, reminders, auth, and security."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.agent.tools import ResolutionTools
from backend.config import Settings, get_settings
from backend.db.database import Base, get_db
from backend.db.models import Conversation, IdempotencyRecord, Shipment, TimelineEvent
from backend.integrations.tms_client import TMSClient
from backend.main import create_app
from backend.security.pii import mask_pii_text, tenant_key_vault
from backend.services.automation import process_due_reminders


@pytest.fixture()
def isolated_env():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(bind=engine)
    TestingSession = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)

    def override_get_db():
        db = TestingSession()
        try:
            yield db
        finally:
            db.close()

    app = create_app()
    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as tc:
        tc.testing_session = TestingSession  # type: ignore[attr-defined]
        yield tc, TestingSession
    tenant_key_vault.clear()


def test_lost_response_recovery_reconciles_without_duplicate_write(isolated_env):
    """Exact scenario: POST succeeds on TMS -> response lost (timeout) -> GET verifies -> NO duplicate POST."""
    _tc, TestingSession = isolated_env
    post_calls = 0
    get_calls = 0
    remote_state = {"awb": "DLVLOST1", "status": "ndr_open"}

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal post_calls, get_calls
        if request.method == "POST" and request.url.path == "/v1/shipments/DLVLOST1/reattempt":
            post_calls += 1
            # TMS actually applied the update...
            remote_state["status"] = "rescheduled"
            remote_state["scheduled_date"] = "2026-12-28"
            remote_state["scheduled_slot"] = "morning"
            # ...but response is lost!
            raise httpx.ReadTimeout("Simulated lost response")
        if request.method == "GET" and request.url.path == "/v1/shipments/DLVLOST1":
            get_calls += 1
            return httpx.Response(200, json=remote_state)
        return httpx.Response(404)

    settings = Settings(tms_base_url="https://tms.test", tms_api_key="live-k", tms_max_retries=1, tms_rate_limit_per_min=100)
    tms = TMSClient(
        settings=settings,
        http_client=httpx.Client(base_url="https://tms.test", transport=httpx.MockTransport(handler)),
        force_live=True,
    )

    with TestingSession() as db:
        s = Shipment(awb="DLVLOST1", brand="boAt", status="ndr_open", payment_mode="COD", cod_amount=999, city="Delhi", pincode="110016")
        db.add(s)
        db.commit()

        tools = ResolutionTools(db, tms)
        res = tools.execute_reattempt(shipment=s, conversation_id="C-LOST-1", target_date="2026-12-28", slot="morning")
        assert res["ok"] is True
        assert res.get("reconciled") is True
        assert post_calls == 1
        assert get_calls >= 1

        # Repeating the exact same call must return cached success, zero extra POST
        res2 = tools.execute_reattempt(shipment=s, conversation_id="C-LOST-1", target_date="2026-12-28", slot="morning")
        assert res2["ok"] is True
        assert res2["cached"] is True
        assert post_calls == 1

        idem = db.query(IdempotencyRecord).one()
        assert idem.status == "succeeded"
        assert idem.verified is True


def test_webhook_ingestion_dedup_and_opt_out(isolated_env):
    tc, _TestingSession = isolated_env
    payload = {
        "ndr_id": "NDRWH001",
        "awb": "DLVWH001",
        "brand": "Plum",
        "reason_code": "CUSTOMER_NOT_REACHABLE",
        "customer": {"name": "Asha", "phone": "9876543210", "preferred_language": "en"},
        "address": {"line1": "10 Main St", "city": "Mumbai", "pincode": "400013"},
        "cod_amount": 599,
    }
    r1 = tc.post("/api/webhooks/ndr", json=payload)
    assert r1.status_code == 200
    assert r1.json()["status"] == "ingested"
    assert r1.json()["conversation_started"] is True

    # Duplicate event ignored cleanly
    r2 = tc.post("/api/webhooks/ndr", json=payload)
    assert r2.status_code == 200
    assert r2.json()["status"] == "duplicate"


def test_due_reminders_send_once_then_escalate(isolated_env):
    _tc, TestingSession = isolated_env
    with TestingSession() as db:
        db.add(Shipment(awb="DLVREM1", brand="Snitch", status="ndr_open", payment_mode="COD", cod_amount=499, city="Pune", pincode="411021"))
        past = datetime.now(timezone.utc) - timedelta(minutes=5)
        db.add(
            Conversation(
                id="C-REM-1",
                awb="DLVREM1",
                reason_code="CUSTOMER_NOT_REACHABLE",
                language="en",
                state="awaiting_reply",
                outcome="open",
                next_reminder_at=past,
            )
        )
        db.commit()

        tms = TMSClient(settings=Settings(tms_api_key=""))
        r1 = process_due_reminders(db, tms)
        assert r1["reminded"] == 1
        assert r1["escalated"] == 0

        # Force due again -> must escalate instead of sending a 2nd reminder
        conv = db.get(Conversation, "C-REM-1")
        conv.next_reminder_at = past
        db.commit()
        r2 = process_due_reminders(db, tms)
        assert r2["reminded"] == 0
        assert r2["escalated"] == 1

        conv = db.get(Conversation, "C-REM-1")
        assert conv.outcome == "handed_to_ops"
        assert conv.reminder_count == 1
        assert conv.human_takeover is True


def test_operator_auth_enforced_when_configured(isolated_env, monkeypatch):
    tc, TestingSession = isolated_env
    with TestingSession() as db:
        db.add(Shipment(awb="DLVAUTH1", brand="Plum", status="ndr_open", payment_mode="COD", cod_amount=300, city="Jaipur", pincode="302001"))
        db.add(Conversation(id="C-AUTH-1", awb="DLVAUTH1", reason_code="CUSTOMER_NOT_REACHABLE", language="en", state="awaiting_reply", outcome="open"))
        db.commit()

    monkeypatch.setenv("OPS_AUTH_ENABLED", "true")
    monkeypatch.setenv("OPERATOR_API_KEY", "op-secret-123")
    get_settings.cache_clear()
    try:
        unauth = tc.post("/api/conversations/C-AUTH-1/takeover", json={"enabled": True})
        assert unauth.status_code == 401

        wrong = tc.post("/api/conversations/C-AUTH-1/takeover", json={"enabled": True}, headers={"X-Operator-Key": "wrong"})
        assert wrong.status_code == 403

        ok = tc.post(
            "/api/conversations/C-AUTH-1/takeover",
            json={"enabled": True},
            headers={"X-Operator-Key": "op-secret-123", "X-Operator-Id": "fatima"},
        )
        assert ok.status_code == 200
        assert ok.json()["human_takeover"] is True

        with TestingSession() as db:
            ev = db.query(TimelineEvent).filter_by(awb="DLVAUTH1", event_type="human_takeover_toggled").one()
            assert "fatima" in ev.detail
    finally:
        get_settings.cache_clear()


def test_pii_masking_hides_api_keys_and_pincodes():
    raw = 'tms_api_key="supersecret123" pin 560038 phone 9876543210'
    masked = mask_pii_text(raw, mask_pincode=True)
    assert "supersecret123" not in masked
    assert "560038" not in masked
    assert "9876543210" not in masked


def test_request_size_limit_rejects_oversized_body(isolated_env):
    tc, _ = isolated_env
    big = "x" * 2_000_000
    resp = tc.post("/api/eval/conversations", content=big, headers={"Content-Type": "application/json"})
    assert resp.status_code == 413
