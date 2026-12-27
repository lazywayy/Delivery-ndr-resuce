"""SQLAlchemy ORM models for NDR Rescue persistence."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.db.database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Shipment(Base):
    __tablename__ = "shipments"
    __table_args__ = (
        UniqueConstraint("company_id", "awb", name="uq_shipment_company_awb"),
        UniqueConstraint("company_id", "id", name="uq_shipment_company_id"),
    )

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid4())
    )
    company_id: Mapped[str] = mapped_column(
        ForeignKey("companies.id"), index=True, nullable=False
    )
    awb: Mapped[str] = mapped_column(String(64), nullable=False)
    brand: Mapped[str] = mapped_column(String(128), index=True)
    status: Mapped[str] = mapped_column(String(32), default="ndr_open", index=True)
    payment_mode: Mapped[str] = mapped_column(String(16), default="COD")
    cod_amount: Mapped[int] = mapped_column(Integer, default=0)
    attempt_no: Mapped[int] = mapped_column(Integer, default=1)
    customer_name: Mapped[str] = mapped_column(String(128), default="")
    customer_phone: Mapped[str] = mapped_column(String(32), default="")
    preferred_language: Mapped[str | None] = mapped_column(String(16), nullable=True)
    address_line1: Mapped[str] = mapped_column(String(256), default="")
    address_landmark: Mapped[str] = mapped_column(String(256), default="")
    city: Mapped[str] = mapped_column(String(64), index=True, default="")
    pincode: Mapped[str] = mapped_column(String(16), index=True, default="")
    items: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    scheduled_date: Mapped[str | None] = mapped_column(String(16), nullable=True)
    scheduled_slot: Mapped[str | None] = mapped_column(String(16), nullable=True)
    rto_reason: Mapped[str | None] = mapped_column(String(256), nullable=True)
    opted_out: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class NDREvent(Base):
    __tablename__ = "ndr_events"
    __table_args__ = (
        UniqueConstraint("company_id", "ndr_id", name="uq_ndr_company_ndr_id"),
        UniqueConstraint("company_id", "id", name="uq_ndr_company_id"),
        ForeignKeyConstraint(
            ["company_id", "awb"],
            ["shipments.company_id", "shipments.awb"],
            name="fk_ndr_company_shipment",
        ),
    )

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid4())
    )
    company_id: Mapped[str] = mapped_column(
        ForeignKey("companies.id"), index=True, nullable=False
    )
    ndr_id: Mapped[str] = mapped_column(String(64), nullable=False)
    awb: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    reason_code: Mapped[str] = mapped_column(String(64), index=True)
    courier_remark: Mapped[str] = mapped_column(Text, default="")
    attempt_no: Mapped[int] = mapped_column(Integer, default=1)
    attempted_at: Mapped[str] = mapped_column(String(64), default="")
    status: Mapped[str] = mapped_column(String(32), default="open", index=True)
    source: Mapped[str] = mapped_column(String(32), default="pilot_pack")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Conversation(Base):
    __tablename__ = "conversations"
    __table_args__ = (
        UniqueConstraint("company_id", "id", name="uq_conversation_company_id"),
        ForeignKeyConstraint(
            ["company_id", "awb"],
            ["shipments.company_id", "shipments.awb"],
            name="fk_conversation_company_shipment",
        ),
        ForeignKeyConstraint(
            ["company_id", "ndr_id"],
            ["ndr_events.company_id", "ndr_events.ndr_id"],
            name="fk_conversation_company_ndr",
        ),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    company_id: Mapped[str] = mapped_column(
        ForeignKey("companies.id"), index=True, nullable=False
    )
    awb: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    ndr_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    reason_code: Mapped[str] = mapped_column(String(64), index=True)
    language: Mapped[str] = mapped_column(String(16), default="en")
    state: Mapped[str] = mapped_column(String(32), default="initiated", index=True)
    # Outcomes: rescued_reattempt | rescued_address | rescued_prepaid | rto | opt_out |
    # closed_politely | handed_to_ops | pending_ops | open
    outcome: Mapped[str] = mapped_column(String(64), default="open", index=True)
    last_action: Mapped[str | None] = mapped_column(String(64), nullable=True)
    pending_action: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    collected_slots: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    reminder_count: Mapped[int] = mapped_column(Integer, default=0)
    human_takeover: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    operator_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    resolved_by: Mapped[str | None] = mapped_column(String(16), nullable=True)
    tenant_key_hash: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    opted_out: Mapped[bool] = mapped_column(Boolean, default=False)
    next_reminder_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    reminder_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    llm_input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    llm_output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    estimated_cost_inr: Mapped[float] = mapped_column(Float, default=0.0)
    is_eval: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Message(Base):
    __tablename__ = "messages"
    __table_args__ = (
        ForeignKeyConstraint(
            ["company_id", "conversation_id"],
            ["conversations.company_id", "conversations.id"],
            name="fk_message_company_conversation",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    company_id: Mapped[str] = mapped_column(
        ForeignKey("companies.id"), index=True, nullable=False
    )
    conversation_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    role: Mapped[str] = mapped_column(String(16))
    content: Mapped[str] = mapped_column(Text)
    language: Mapped[str] = mapped_column(String(16), default="en")
    intent: Mapped[str | None] = mapped_column(String(64), nullable=True)
    action: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class TimelineEvent(Base):
    __tablename__ = "timeline_events"
    __table_args__ = (
        ForeignKeyConstraint(
            ["company_id", "awb"],
            ["shipments.company_id", "shipments.awb"],
            name="fk_timeline_company_shipment",
        ),
        ForeignKeyConstraint(
            ["company_id", "conversation_id"],
            ["conversations.company_id", "conversations.id"],
            name="fk_timeline_company_conversation",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    company_id: Mapped[str] = mapped_column(
        ForeignKey("companies.id"), index=True, nullable=False
    )
    awb: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    conversation_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    event_type: Mapped[str] = mapped_column(String(64), index=True)
    detail: Mapped[str] = mapped_column(Text, default="")
    actor: Mapped[str] = mapped_column(String(32), default="system")
    status: Mapped[str] = mapped_column(String(32), default="ok")
    meta: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class IdempotencyRecord(Base):
    __tablename__ = "idempotency_records"
    __table_args__ = (
        UniqueConstraint(
            "company_id", "conversation_id", "action_type", "payload_fingerprint",
            name="uq_idem_company_logical_action",
        ),
        ForeignKeyConstraint(
            ["company_id", "awb"],
            ["shipments.company_id", "shipments.awb"],
            name="fk_idem_company_shipment",
        ),
        ForeignKeyConstraint(
            ["company_id", "conversation_id"],
            ["conversations.company_id", "conversations.id"],
            name="fk_idem_company_conversation",
        ),
    )

    idempotency_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    company_id: Mapped[str] = mapped_column(
        ForeignKey("companies.id"), index=True, nullable=False
    )
    awb: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    conversation_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    action_type: Mapped[str] = mapped_column(String(32), index=True)
    payload_fingerprint: Mapped[str] = mapped_column(String(128))
    status: Mapped[str] = mapped_column(String(32), default="pending")
    verified: Mapped[bool] = mapped_column(Boolean, default=False)
    request_payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    response_payload: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class TMSAuditLog(Base):
    __tablename__ = "tms_audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    company_id: Mapped[str] = mapped_column(
        ForeignKey("companies.id"), index=True, nullable=False
    )
    method: Mapped[str] = mapped_column(String(16))
    path: Mapped[str] = mapped_column(String(256), index=True)
    status_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    request_redacted: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    response_redacted: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    duration_ms: Mapped[float] = mapped_column(Float, default=0.0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Company(Base):
    """A tenant workspace that owns operational data and employees."""

    __tablename__ = "companies"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(160))
    slug: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )

    employees: Mapped[list["Employee"]] = relationship(back_populates="company")


class Employee(Base):
    """A human operator account belonging to exactly one company."""

    __tablename__ = "employees"
    __table_args__ = (
        UniqueConstraint("company_id", "email", name="uq_employee_company_email"),
        UniqueConstraint("company_id", "id", name="uq_employee_company_id"),
        CheckConstraint(
            "role IN ('admin', 'manager', 'operator')",
            name="ck_employee_role",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    company_id: Mapped[str] = mapped_column(
        ForeignKey("companies.id"), index=True, nullable=False
    )
    email: Mapped[str] = mapped_column(String(254), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(512), nullable=False)
    role: Mapped[str] = mapped_column(String(16), default="operator", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )

    company: Mapped["Company"] = relationship(back_populates="employees")
    sessions: Mapped[list["AuthSession"]] = relationship(
        back_populates="employee",
        foreign_keys="AuthSession.company_id,AuthSession.employee_id",
    )


class AuthSession(Base):
    """A revocable server-side login session; never stores the raw token."""

    __tablename__ = "auth_sessions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["company_id", "employee_id"],
            ["employees.company_id", "employees.id"],
            name="fk_session_employee_company",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    employee_id: Mapped[str] = mapped_column(
        String(36), index=True, nullable=False
    )
    company_id: Mapped[str] = mapped_column(
        String(36), index=True, nullable=False
    )
    token_hash: Mapped[str] = mapped_column(
        String(64), unique=True, index=True, nullable=False
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), index=True, nullable=False
    )
    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    last_seen_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    employee: Mapped["Employee"] = relationship(
        back_populates="sessions",
        foreign_keys=[company_id, employee_id],
    )
