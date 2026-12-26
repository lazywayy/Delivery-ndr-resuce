"""End-to-end API, conversation workflow, takeover, reminder, and eval endpoint tests."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.db.database import Base, get_db
from backend.db.models import IdempotencyRecord, NDREvent, Shipment
from backend.main import create_app


@pytest.fixture()
def client():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(bind=engine)
    TestingSession = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)

    with TestingSession() as db:
        db.add(
            Shipment(
                awb="DLVTEST001",
                brand="Bewakoof",
                status="ndr_open",
                payment_mode="COD",
                cod_amount=799,
                attempt_no=1,
                customer_name="Test User",
                customer_phone="9876543210",
                preferred_language="en",
                address_line1="12 Old St",
                city="Bengaluru",
                pincode="560038",
            )
        )
        db.add(
            NDREvent(
                ndr_id="NDRTEST001",
                awb="DLVTEST001",
                reason_code="CUSTOMER_NOT_REACHABLE",
                courier_remark="Phone off",
                attempt_no=1,
                status="open",
            )
        )
        db.commit()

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
        yield tc


def test_health_endpoint(client: TestClient):
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"


def test_eval_reattempt_flow_and_idempotency(client: TestClient):
    r1 = client.post("/api/eval/conversations", json={"awb": "DLVTEST001", "reason_code": "CUSTOMER_NOT_REACHABLE", "language": "hinglish"})
    assert r1.status_code == 201
    cid = r1.json()["conversation_id"]

    r2 = client.post(f"/api/eval/conversations/{cid}/messages", json={"message": "Main ghar pe nahi tha, parso subah theek hai"})
    assert r2.status_code == 200
    assert r2.json()["state"] == "awaiting_confirmation"

    r3 = client.post(f"/api/eval/conversations/{cid}/messages", json={"message": "Haan sahi hai"})
    assert r3.status_code == 200
    assert r3.json()["outcome"] == "rescued_reattempt"
    assert r3.json()["action"] == "reattempt"

    with client.testing_session() as db:  # type: ignore[attr-defined]
        count = db.query(IdempotencyRecord).count()
        assert count == 1


def test_eval_address_invalid_pincode_then_valid(client: TestClient):
    r1 = client.post("/api/eval/conversations", json={"awb": "DLVTEST001", "reason_code": "ADDRESS_ISSUE", "language": "en"})
    cid = r1.json()["conversation_id"]

    r2 = client.post(f"/api/eval/conversations/{cid}/messages", json={"message": "Wrong address. Flat 302, Shanti Apartments, near SBI ATM, 56003"})
    assert r2.json()["action"] == "pincode_rejected"

    r3 = client.post(f"/api/eval/conversations/{cid}/messages", json={"message": "Sorry, 560038"})
    assert r3.json()["state"] == "awaiting_confirmation"

    r4 = client.post(f"/api/eval/conversations/{cid}/messages", json={"message": "Yes, correct"})
    assert r4.json()["outcome"] == "rescued_address"


def test_eval_prepaid_and_rto_and_stop(client: TestClient):
    # Prepaid
    p1 = client.post("/api/eval/conversations", json={"reason_code": "COD_NOT_READY", "language": "hi", "brand": "Snitch"})
    pcid = p1.json()["conversation_id"]
    client.post(f"/api/eval/conversations/{pcid}/messages", json={"message": "नकद नहीं था। क्या मैं ऑनलाइन भुगतान कर सकता हूँ?"})
    p3 = client.post(f"/api/eval/conversations/{pcid}/messages", json={"message": "हाँ, सही है"})
    assert p3.json()["outcome"] == "rescued_prepaid"

    # RTO
    t1 = client.post("/api/eval/conversations", json={"reason_code": "CUSTOMER_REFUSED", "language": "en", "brand": "boAt"})
    tcid = t1.json()["conversation_id"]
    client.post(f"/api/eval/conversations/{tcid}/messages", json={"message": "I never ordered this. Cancel it."})
    t3 = client.post(f"/api/eval/conversations/{tcid}/messages", json={"message": "Yes, correct"})
    assert t3.json()["outcome"] == "rto"

    # STOP opt-out suppresses future replies
    s1 = client.post("/api/eval/conversations", json={"reason_code": "CUSTOMER_NOT_REACHABLE", "language": "en", "brand": "Plum"})
    scid = s1.json()["conversation_id"]
    s2 = client.post(f"/api/eval/conversations/{scid}/messages", json={"message": "STOP"})
    assert s2.json()["outcome"] == "opt_out"
    s3 = client.post(f"/api/eval/conversations/{scid}/messages", json={"message": "Hello?"})
    assert s3.json()["reply"] == ""


def test_reminder_max_one_then_hand_to_ops(client: TestClient):
    r1 = client.post("/api/conversations", json={"awb": "DLVTEST001", "reason_code": "CUSTOMER_NOT_REACHABLE"})
    cid = r1.json()["id"]

    rem1 = client.post(f"/api/conversations/{cid}/reminder").json()
    assert rem1["status"] == "reminder_sent"
    assert rem1["reminder_count"] == 1

    rem2 = client.post(f"/api/conversations/{cid}/reminder").json()
    assert rem2["status"] == "handed_to_ops"
    assert rem2["outcome"] == "handed_to_ops"


def test_human_takeover_and_operator_message(client: TestClient):
    r1 = client.post("/api/conversations", json={"awb": "DLVTEST001", "reason_code": "CUSTOMER_NOT_REACHABLE"})
    cid = r1.json()["id"]

    t = client.post(f"/api/conversations/{cid}/takeover", json={"enabled": True})
    assert t.json()["human_takeover"] is True

    # AI should stay silent during takeover
    c = client.post(f"/api/conversations/{cid}/messages", json={"message": "Hello?"})
    assert c.json()["suppressed"] is True
    assert c.json()["reply"] == ""

    # Operator can reply
    op = client.post(f"/api/conversations/{cid}/operator-message", json={"message": "Hi, this is Fatima from Dellivery."})
    assert op.status_code == 200
    assert op.json()["messages"][-1]["role"] == "operator"
