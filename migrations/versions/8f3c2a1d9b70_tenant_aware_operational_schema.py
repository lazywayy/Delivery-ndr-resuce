"""Introduce tenant-aware operational schema.

Revision ID: 8f3c2a1d9b70
Revises: 25a27c2c8893
"""

from alembic import op
import sqlalchemy as sa


revision = "8f3c2a1d9b70"
down_revision = "25a27c2c8893"
branch_labels = None
depends_on = None

DEV_ID = "00000000-0000-4000-8000-000000000001"
EVAL_ID = "00000000-0000-4000-8000-000000000002"


def _add_tenant_column(table):
    op.add_column(
        table,
        sa.Column("company_id", sa.String(36), nullable=True),
    )
    op.execute(
        sa.text(f"UPDATE {table} SET company_id = :company_id")
        .bindparams(company_id=DEV_ID)
    )
    op.alter_column(table, "company_id", nullable=False)


def _add_uuid_column(table):
    op.add_column(
        table,
        sa.Column("id", sa.String(36), nullable=True),
    )
    op.execute(
        sa.text(f"UPDATE {table} SET id = gen_random_uuid()::text")
    )
    op.alter_column(table, "id", nullable=False)


def upgrade():
    # Create the tenant registry and the fixed Development workspace.
    op.create_table(
        "companies",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("name", sa.String(160), nullable=False),
        sa.Column("slug", sa.String(80), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_companies_slug", "companies", ["slug"], unique=True)

    op.execute(
        sa.text("""
            INSERT INTO companies
                (id, name, slug, is_active, created_at, updated_at)
            VALUES
                (:dev_id, 'Development Workspace', 'development', TRUE, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP),
                (:eval_id, 'Evaluation Workspace', 'evaluation', TRUE, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
        """).bindparams(dev_id=DEV_ID, eval_id=EVAL_ID)
    )

    # Add new identifiers before replacing the old primary keys.
    _add_uuid_column("shipments")
    _add_uuid_column("ndr_events")

    # Add tenant ownership to every existing operational table.
    for table in (
        "shipments",
        "ndr_events",
        "conversations",
        "messages",
        "timeline_events",
        "idempotency_records",
        "tms_audit_logs",
    ):
        _add_tenant_column(table)

    # Remove legacy single-column foreign keys.
    op.drop_constraint("conversations_awb_fkey", "conversations", type_="foreignkey")
    op.drop_constraint("conversations_ndr_id_fkey", "conversations", type_="foreignkey")
    op.drop_constraint("idempotency_records_awb_fkey", "idempotency_records", type_="foreignkey")
    op.drop_constraint("idempotency_records_conversation_id_fkey", "idempotency_records", type_="foreignkey")
    op.drop_constraint("messages_conversation_id_fkey", "messages", type_="foreignkey")
    op.drop_constraint("ndr_events_awb_fkey", "ndr_events", type_="foreignkey")
    op.drop_constraint("timeline_events_awb_fkey", "timeline_events", type_="foreignkey")

    # Replace old primary keys with stable UUID / existing record IDs.
    op.drop_constraint("shipments_pkey", "shipments", type_="primary")
    op.drop_constraint("ndr_events_pkey", "ndr_events", type_="primary")
    op.create_primary_key("shipments_pkey", "shipments", ["id"])
    op.create_primary_key("ndr_events_pkey", "ndr_events", ["id"])

    # Replace the old idempotency uniqueness rule.
    op.drop_constraint("uq_idem_logical_action", "idempotency_records", type_="unique")

    # Parent keys required by tenant-aware composite foreign keys.
    op.create_unique_constraint(
        "uq_shipment_company_awb", "shipments", ["company_id", "awb"]
    )
    op.create_unique_constraint(
        "uq_shipment_company_id", "shipments", ["company_id", "id"]
    )
    op.create_unique_constraint(
        "uq_ndr_company_ndr_id", "ndr_events", ["company_id", "ndr_id"]
    )
    op.create_unique_constraint(
        "uq_ndr_company_id", "ndr_events", ["company_id", "id"]
    )
    op.create_unique_constraint(
        "uq_conversation_company_id", "conversations", ["company_id", "id"]
    )

    # Every operational table belongs to a registered company.
    for table in (
        "shipments",
        "ndr_events",
        "conversations",
        "messages",
        "timeline_events",
        "idempotency_records",
        "tms_audit_logs",
    ):
        op.create_foreign_key(
            f"fk_{table}_company",
            table,
            "companies",
            ["company_id"],
            ["id"],
        )
        op.create_index(
            f"ix_{table}_company_id",
            table,
            ["company_id"],
        )

    # Tenant-aware relationships.
    op.create_foreign_key(
        "fk_ndr_company_shipment",
        "ndr_events", "shipments",
        ["company_id", "awb"],
        ["company_id", "awb"],
    )
    op.create_foreign_key(
        "fk_conversation_company_shipment",
        "conversations", "shipments",
        ["company_id", "awb"],
        ["company_id", "awb"],
    )
    op.create_foreign_key(
        "fk_conversation_company_ndr",
        "conversations", "ndr_events",
        ["company_id", "ndr_id"],
        ["company_id", "ndr_id"],
    )
    op.create_foreign_key(
        "fk_message_company_conversation",
        "messages", "conversations",
        ["company_id", "conversation_id"],
        ["company_id", "id"],
    )
    op.create_foreign_key(
        "fk_timeline_company_shipment",
        "timeline_events", "shipments",
        ["company_id", "awb"],
        ["company_id", "awb"],
    )
    op.create_foreign_key(
        "fk_timeline_company_conversation",
        "timeline_events", "conversations",
        ["company_id", "conversation_id"],
        ["company_id", "id"],
    )
    op.create_foreign_key(
        "fk_idem_company_shipment",
        "idempotency_records", "shipments",
        ["company_id", "awb"],
        ["company_id", "awb"],
    )
    op.create_foreign_key(
        "fk_idem_company_conversation",
        "idempotency_records", "conversations",
        ["company_id", "conversation_id"],
        ["company_id", "id"],
    )

    op.create_unique_constraint(
        "uq_idem_company_logical_action",
        "idempotency_records",
        ["company_id", "conversation_id", "action_type", "payload_fingerprint"],
    )

    # Employee accounts. No accounts or passwords are invented here.
    op.create_table(
        "employees",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("company_id", sa.String(36), nullable=False),
        sa.Column("email", sa.String(254), nullable=False),
        sa.Column("password_hash", sa.String(512), nullable=False),
        sa.Column("role", sa.String(16), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"]),
        sa.UniqueConstraint("company_id", "email", name="uq_employee_company_email"),
        sa.UniqueConstraint("company_id", "id", name="uq_employee_company_id"),
        sa.CheckConstraint(
            "role IN ('admin', 'manager', 'operator')",
            name="ck_employee_role",
        ),
    )
    op.create_index("ix_employees_company_id", "employees", ["company_id"])

    # Revocable sessions are created only when a real employee is registered.
    op.create_table(
        "auth_sessions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("employee_id", sa.String(36), nullable=False),
        sa.Column("company_id", sa.String(36), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["company_id", "employee_id"],
            ["employees.company_id", "employees.id"],
            name="fk_session_employee_company",
        ),
    )
    op.create_index("ix_auth_sessions_employee_id", "auth_sessions", ["employee_id"])
    op.create_index("ix_auth_sessions_company_id", "auth_sessions", ["company_id"])
    op.create_index("ix_auth_sessions_token_hash", "auth_sessions", ["token_hash"], unique=True)
    op.create_index("ix_auth_sessions_expires_at", "auth_sessions", ["expires_at"])


def downgrade():
    raise RuntimeError(
        "This tenant migration is intentionally forward-only. "
        "Restoring the pre-tenant schema requires a verified database restore."
    )
