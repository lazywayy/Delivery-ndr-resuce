"""Database integrity tests for company, employee, and session models."""

from __future__ import annotations

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.db.database import Base
from backend.db.models import (
    AuthSession,
    Company,
    Employee,
    Shipment,
    NDREvent,
    Conversation,
    Message,
    TimelineEvent,
    IdempotencyRecord,
)
from datetime import datetime, timedelta, timezone


@pytest.fixture()
def db():
    engine = create_engine("sqlite://")

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection, _record):
        cursor = connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(engine)

    with Session(engine) as session:
        yield session

    engine.dispose()


def add_company(db: Session, company_id: str, slug: str):
    company = Company(id=company_id, name=slug.title(), slug=slug)
    db.add(company)
    db.flush()
    return company


def add_employee(
    db: Session,
    employee_id: str,
    company_id: str,
    email: str,
    role: str = "operator",
):
    employee = Employee(
        id=employee_id,
        company_id=company_id,
        email=email,
        password_hash="test-only-password-hash",
        role=role,
    )
    db.add(employee)
    db.flush()
    return employee


def add_session(
    db: Session,
    session_id: str,
    employee_id: str,
    company_id: str,
):
    db.add(
        AuthSession(
            id=session_id,
            employee_id=employee_id,
            company_id=company_id,
            token_hash=f"{session_id:0<64}",
            expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
        )
    )


def test_valid_session_belongs_to_employee_company(db):
    add_company(db, "company-a", "company-a")
    add_employee(db, "employee-a", "company-a", "operator@example.test")
    add_session(db, "session-a", "employee-a", "company-a")
    db.commit()

    assert db.query(AuthSession).count() == 1


def test_session_cannot_assign_employee_to_another_company(db):
    add_company(db, "company-a", "company-a")
    add_company(db, "company-b", "company-b")
    add_employee(db, "employee-a", "company-a", "operator@example.test")
    db.commit()

    add_session(db, "session-bad", "employee-a", "company-b")

    with pytest.raises(IntegrityError):
        db.commit()


def test_employee_email_is_unique_inside_company(db):
    add_company(db, "company-a", "company-a")
    add_employee(db, "employee-a", "company-a", "same@example.test")
    db.commit()

    with pytest.raises(IntegrityError):
        add_employee(db, "employee-b", "company-a", "same@example.test")
    db.rollback()


def test_same_email_can_exist_in_different_companies(db):
    add_company(db, "company-a", "company-a")
    add_company(db, "company-b", "company-b")
    add_employee(db, "employee-a", "company-a", "same@example.test")
    add_employee(db, "employee-b", "company-b", "same@example.test")
    db.commit()

    assert db.query(Employee).count() == 2


def test_employee_role_is_restricted_to_supported_roles(db):
    add_company(db, "company-a", "company-a")
    with pytest.raises(IntegrityError):
        add_employee(
            db,
            "employee-a",
            "company-a",
            "operator@example.test",
            role="superuser",
        )
    db.rollback()


def add_shipment(db, company_id, awb):
    shipment = Shipment(
        company_id=company_id,
        awb=awb,
        brand="Test Brand",
    )
    db.add(shipment)
    db.flush()
    return shipment


def add_ndr(db, company_id, ndr_id, awb):
    event = NDREvent(
        company_id=company_id,
        ndr_id=ndr_id,
        awb=awb,
        reason_code="CUSTOMER_NOT_REACHABLE",
    )
    db.add(event)
    db.flush()
    return event


def add_conversation(db, company_id, conversation_id, awb, ndr_id=None):
    conversation = Conversation(
        id=conversation_id,
        company_id=company_id,
        awb=awb,
        ndr_id=ndr_id,
        reason_code="CUSTOMER_NOT_REACHABLE",
    )
    db.add(conversation)
    db.flush()
    return conversation


def test_same_awb_and_ndr_id_can_exist_in_different_companies(db):
    add_company(db, "company-a", "company-a")
    add_company(db, "company-b", "company-b")

    add_shipment(db, "company-a", "AWB-SHARED")
    add_shipment(db, "company-b", "AWB-SHARED")

    add_ndr(db, "company-a", "NDR-SHARED", "AWB-SHARED")
    add_ndr(db, "company-b", "NDR-SHARED", "AWB-SHARED")
    db.commit()

    assert db.query(Shipment).count() == 2
    assert db.query(NDREvent).count() == 2


def test_ndr_cannot_reference_another_company_shipment(db):
    add_company(db, "company-a", "company-a")
    add_company(db, "company-b", "company-b")
    add_shipment(db, "company-a", "AWB-A")
    add_shipment(db, "company-b", "AWB-B")
    db.commit()

    with pytest.raises(IntegrityError):
        add_ndr(db, "company-b", "NDR-B", "AWB-A")
        db.commit()
    db.rollback()


def test_conversation_cannot_reference_another_company_shipment(db):
    add_company(db, "company-a", "company-a")
    add_company(db, "company-b", "company-b")
    add_shipment(db, "company-a", "AWB-A")
    add_shipment(db, "company-b", "AWB-B")
    db.commit()

    with pytest.raises(IntegrityError):
        add_conversation(db, "company-b", "CONV-B", "AWB-A")
        db.commit()
    db.rollback()


def test_conversation_cannot_reference_another_company_ndr(db):
    add_company(db, "company-a", "company-a")
    add_company(db, "company-b", "company-b")
    add_shipment(db, "company-a", "AWB-A")
    add_shipment(db, "company-b", "AWB-B")
    add_ndr(db, "company-a", "NDR-A", "AWB-A")
    add_ndr(db, "company-b", "NDR-B", "AWB-B")
    db.commit()

    with pytest.raises(IntegrityError):
        add_conversation(db, "company-b", "CONV-B", "AWB-B", "NDR-A")
        db.commit()
    db.rollback()


def test_message_cannot_reference_another_company_conversation(db):
    add_company(db, "company-a", "company-a")
    add_company(db, "company-b", "company-b")
    add_shipment(db, "company-a", "AWB-A")
    add_shipment(db, "company-b", "AWB-B")
    add_conversation(db, "company-a", "CONV-A", "AWB-A")
    db.commit()

    with pytest.raises(IntegrityError):
        db.add(
            Message(
                company_id="company-b",
                conversation_id="CONV-A",
                role="assistant",
                content="Test",
            )
        )
        db.commit()
    db.rollback()


def test_timeline_cannot_reference_another_company_shipment(db):
    add_company(db, "company-a", "company-a")
    add_company(db, "company-b", "company-b")
    add_shipment(db, "company-a", "AWB-A")
    add_shipment(db, "company-b", "AWB-B")
    db.commit()

    with pytest.raises(IntegrityError):
        db.add(
            TimelineEvent(
                company_id="company-b",
                awb="AWB-A",
                event_type="test",
                detail="Cross-company attempt",
            )
        )
        db.commit()
    db.rollback()


def test_timeline_cannot_reference_another_company_conversation(db):
    add_company(db, "company-a", "company-a")
    add_company(db, "company-b", "company-b")
    add_shipment(db, "company-a", "AWB-A")
    add_shipment(db, "company-b", "AWB-B")
    add_conversation(db, "company-a", "CONV-A", "AWB-A")
    db.commit()

    with pytest.raises(IntegrityError):
        db.add(
            TimelineEvent(
                company_id="company-b",
                awb="AWB-B",
                conversation_id="CONV-A",
                event_type="test",
                detail="Cross-company attempt",
            )
        )
        db.commit()
    db.rollback()


def test_idempotency_record_cannot_reference_another_company_shipment(db):
    add_company(db, "company-a", "company-a")
    add_company(db, "company-b", "company-b")
    add_shipment(db, "company-a", "AWB-A")
    add_shipment(db, "company-b", "AWB-B")
    db.commit()

    with pytest.raises(IntegrityError):
        db.add(
            IdempotencyRecord(
                idempotency_key="idem-cross-company",
                company_id="company-b",
                awb="AWB-A",
                action_type="reattempt",
                payload_fingerprint="fingerprint",
            )
        )
        db.commit()
    db.rollback()


def test_idempotency_record_cannot_reference_another_company_conversation(db):
    add_company(db, "company-a", "company-a")
    add_company(db, "company-b", "company-b")
    add_shipment(db, "company-a", "AWB-A")
    add_shipment(db, "company-b", "AWB-B")
    add_conversation(db, "company-a", "CONV-A", "AWB-A")
    db.commit()

    with pytest.raises(IntegrityError):
        db.add(
            IdempotencyRecord(
                idempotency_key="idem-cross-conversation",
                company_id="company-b",
                awb="AWB-B",
                conversation_id="CONV-A",
                action_type="reattempt",
                payload_fingerprint="fingerprint",
            )
        )
        db.commit()
    db.rollback()
