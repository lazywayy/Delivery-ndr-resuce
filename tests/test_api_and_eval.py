"""End-to-end API, conversation workflow, takeover, reminder, and eval endpoint tests."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.db.database import Base, get_db
from backend.db.models import Company, Conversation, IdempotencyRecord, NDREvent, Shipment
from backend.db.tenants import DEV_COMPANY_ID, DEV_COMPANY_NAME, DEV_COMPANY_SLUG, EVAL_COMPANY_ID, EVAL_COMPANY_NAME, EVAL_COMPANY_SLUG
from backend.main import create_app
from backend.security.pii import fingerprint_api_key, tenant_key_vault


@pytest.fixture()
def client():
    tenant_key_vault.clear()
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(bind=engine)
    TestingSession = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)

    with TestingSession() as db:
        db.add_all([
            Company(id=DEV_COMPANY_ID, name=DEV_COMPANY_NAME, slug=DEV_COMPANY_SLUG),
            Company(id=EVAL_COMPANY_ID, name=EVAL_COMPANY_NAME, slug=EVAL_COMPANY_SLUG),
        ])
        db.add(
            Shipment(
                company_id=DEV_COMPANY_ID,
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
                company_id=DEV_COMPANY_ID,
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
    tenant_key_vault.clear()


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
        count = db.query(IdempotencyRecord).filter_by(company_id=EVAL_COMPANY_ID).count()
        assert count == 1
        assert db.query(IdempotencyRecord).filter_by(company_id=DEV_COMPANY_ID).count() == 0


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

def test_eval_conversation_id_cannot_be_reused(client: TestClient):
    conversation_id = "EVAL-DUPLICATE-001"

    first = client.post(
        "/api/eval/conversations",
        json={
            "awb": "DLVTEST001",
            "reason_code": "CUSTOMER_NOT_REACHABLE",
            "conversation_id": conversation_id,
        },
    )
    assert first.status_code == 201

    second = client.post(
        "/api/eval/conversations",
        json={
            "awb": "DLVTEST001",
            "reason_code": "CUSTOMER_NOT_REACHABLE",
            "conversation_id": conversation_id,
        },
    )
    assert second.status_code == 409


def test_eval_endpoint_rejects_normal_conversation(client: TestClient):
    response = client.post(
        "/api/conversations",
        json={
            "awb": "DLVTEST001",
            "reason_code": "CUSTOMER_NOT_REACHABLE",
        },
    )
    assert response.status_code == 201
    conversation_id = response.json()["id"]

    message = client.post(
        f"/api/eval/conversations/{conversation_id}/messages",
        json={"message": "Hello"},
    )
    assert message.status_code == 404


def test_eval_rejects_another_tenants_tms_key(client: TestClient):
    response = client.post(
        "/api/eval/conversations",
        json={
            "awb": "DLVTEST001",
            "reason_code": "CUSTOMER_NOT_REACHABLE",
        },
    )
    assert response.status_code == 201
    conversation_id = response.json()["conversation_id"]

    tenant_key_vault.set_key_if_absent(conversation_id, "tenant-key-A")

    with client.testing_session() as db:  # type: ignore[attr-defined]
        conversation = db.get(Conversation, conversation_id)
        assert conversation is not None
        conversation.tenant_key_hash = fingerprint_api_key("tenant-key-A")
        db.commit()

    message = client.post(
        f"/api/eval/conversations/{conversation_id}/messages",
        json={"message": "Hello"},
        headers={"X-TMS-API-Key": "tenant-key-B"},
    )
    assert message.status_code == 403


def test_eval_requires_key_after_tenant_vault_is_cleared(client: TestClient):
    response = client.post(
        "/api/eval/conversations",
        json={
            "awb": "DLVTEST001",
            "reason_code": "CUSTOMER_NOT_REACHABLE",
        },
    )
    assert response.status_code == 201
    conversation_id = response.json()["conversation_id"]

    with client.testing_session() as db:  # type: ignore[attr-defined]
        conversation = db.get(Conversation, conversation_id)
        assert conversation is not None
        conversation.tenant_key_hash = fingerprint_api_key("tenant-key-A")
        db.commit()

    tenant_key_vault.clear()

    message = client.post(
        f"/api/eval/conversations/{conversation_id}/messages",
        json={"message": "Hello"},
    )
    assert message.status_code == 401



def test_eval_copies_local_shipment_and_ndr_into_separate_tenant(client: TestClient):
    response = client.post(
        "/api/eval/conversations",
        json={"awb": "DLVTEST001", "ndr_id": "NDRTEST001"},
    )
    assert response.status_code == 201

    with client.testing_session() as db:  # type: ignore[attr-defined]
        dev_shipments = db.query(Shipment).filter_by(
            company_id=DEV_COMPANY_ID,
            awb="DLVTEST001",
        ).count()
        eval_shipments = db.query(Shipment).filter_by(
            company_id=EVAL_COMPANY_ID,
            awb="DLVTEST001",
        ).count()
        eval_ndrs = db.query(NDREvent).filter_by(
            company_id=EVAL_COMPANY_ID,
            ndr_id="NDRTEST001",
        ).count()
        eval_conversations = db.query(Conversation).filter_by(
            company_id=EVAL_COMPANY_ID,
            is_eval=True,
        ).count()
        assert dev_shipments == 1
        assert eval_shipments == 1
        assert eval_ndrs == 1
        assert eval_conversations == 1

        copied = db.query(Shipment).filter_by(
            company_id=EVAL_COMPANY_ID,
            awb="DLVTEST001",
        ).one()
        assert copied.customer_name == ""
        assert copied.customer_phone == ""
        assert copied.address_line1 == ""
        assert copied.address_landmark == ""
        assert copied.pincode == ""
        assert copied.items == []
        assert copied.city == "Bengaluru"
        assert copied.brand == "Bewakoof"



def test_eval_copies_requested_ndr_when_eval_shipment_already_exists(client: TestClient):
    with client.testing_session() as db:  # type: ignore[attr-defined]
        db.add(
            Shipment(
                company_id=EVAL_COMPANY_ID,
                awb="DLVTEST001",
                brand="Evaluation Brand",
                status="ndr_open",
                payment_mode="COD",
                cod_amount=799,
                attempt_no=1,
                customer_name="",
                customer_phone="",
                address_line1="",
                address_landmark="",
                city="Bengaluru",
                pincode="",
                items=[],
            )
        )
        db.commit()

    response = client.post(
        "/api/eval/conversations",
        json={"awb": "DLVTEST001", "ndr_id": "NDRTEST001"},
    )
    assert response.status_code == 201

    with client.testing_session() as db:  # type: ignore[attr-defined]
        assert db.query(Shipment).filter_by(
            company_id=EVAL_COMPANY_ID,
            awb="DLVTEST001",
        ).count() == 1

        copied_ndr = db.query(NDREvent).filter_by(
            company_id=EVAL_COMPANY_ID,
            ndr_id="NDRTEST001",
            awb="DLVTEST001",
        ).one_or_none()
        assert copied_ndr is not None
        assert copied_ndr.source == "eval_local_copy"


def test_eval_message_endpoint_cannot_read_dev_conversation(client: TestClient):
    response = client.post(
        "/api/conversations",
        json={
            "awb": "DLVTEST001",
            "reason_code": "CUSTOMER_NOT_REACHABLE",
        },
    )
    assert response.status_code == 201
    dev_conversation_id = response.json()["id"]

    with client.testing_session() as db:  # type: ignore[attr-defined]
        conversation = db.get(Conversation, dev_conversation_id)
        assert conversation is not None
        assert conversation.company_id == DEV_COMPANY_ID

    message = client.post(
        f"/api/eval/conversations/{dev_conversation_id}/messages",
        json={"message": "This must not reach the development conversation"},
    )
    assert message.status_code == 404
