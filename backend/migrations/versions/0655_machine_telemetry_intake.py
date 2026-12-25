"""Machine telemetry intake sources and the immutable raw message ledger.

Revision ID: 0655
Revises: 0654
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from backend.core.db.tenant_policies import install_statements, tenant_tables

revision = "0655"
down_revision = "0654"
branch_labels = None
depends_on = None

_TABLES = ("machine_intake_sources", "machine_raw_envelopes")


def upgrade() -> None:
    op.create_table(
        "machine_intake_sources",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="active"),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("token_prefix", sa.String(length=16), nullable=False),
        sa.Column("mqtt_config", postgresql.JSONB(), nullable=True),
        sa.Column("mqtt_password_encrypted", sa.Text(), nullable=True),
        sa.Column("mapping_config", postgresql.JSONB(), nullable=False),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "connection_state",
            sa.String(length=16),
            nullable=False,
            server_default="not_configured",
        ),
        sa.Column("worker_heartbeat_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_connected_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_message_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_flush_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("messages_received", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("messages_accepted", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("messages_duplicate", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("messages_ignored", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("messages_rejected", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column(
            "rejection_counts",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint("status IN ('active','paused')", name="ck_machine_intake_source_status"),
        sa.CheckConstraint(
            "connection_state IN "
            "('not_configured','disconnected','connecting','connected','error')",
            name="ck_machine_intake_source_connection",
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "uq_machine_intake_source_token", "machine_intake_sources", ["token_hash"], unique=True
    )
    op.create_index(
        "uq_machine_intake_source_name",
        "machine_intake_sources",
        ["project_id", "name"],
        unique=True,
    )
    op.create_index("ix_machine_intake_sources_tenant_id", "machine_intake_sources", ["tenant_id"])
    op.create_index(
        "ix_machine_intake_sources_project_id", "machine_intake_sources", ["project_id"]
    )

    op.create_table(
        "machine_raw_envelopes",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("message_key", sa.String(length=512), nullable=False),
        sa.Column("transport", sa.String(length=8), nullable=False),
        sa.Column("topic", sa.Text(), nullable=False),
        sa.Column("captured_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("payload", sa.LargeBinary(), nullable=False),
        sa.Column("payload_encoding", sa.String(length=8), nullable=False, server_default="zlib"),
        sa.Column("disposition", sa.String(length=16), nullable=False),
        sa.Column("rejection_code", sa.String(length=64), nullable=True),
        sa.CheckConstraint(
            "transport IN ('mqtt','http')", name="ck_machine_raw_envelope_transport"
        ),
        sa.CheckConstraint(
            "disposition IN ('accepted','ignored','rejected')",
            name="ck_machine_raw_envelope_disposition",
        ),
        sa.CheckConstraint(
            "(disposition = 'accepted' AND rejection_code IS NULL) OR "
            "(disposition IN ('ignored','rejected') AND rejection_code IS NOT NULL)",
            name="ck_machine_raw_envelope_rejection",
        ),
        sa.CheckConstraint("size_bytes > 0", name="ck_machine_raw_envelope_size"),
        sa.CheckConstraint(
            "content_hash ~ '^[0-9a-f]{64}$'", name="ck_machine_raw_envelope_content_hash"
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["source_id"], ["machine_intake_sources.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "uq_machine_raw_envelope_message",
        "machine_raw_envelopes",
        ["source_id", "message_key"],
        unique=True,
    )
    op.create_index(
        "ix_machine_raw_envelope_source_received",
        "machine_raw_envelopes",
        ["source_id", "received_at"],
    )
    op.create_index(
        "ix_machine_raw_envelope_project_received",
        "machine_raw_envelopes",
        ["project_id", "received_at"],
    )
    op.create_index("ix_machine_raw_envelopes_tenant_id", "machine_raw_envelopes", ["tenant_id"])
    op.execute(
        """
        CREATE FUNCTION reject_machine_raw_envelope_update()
        RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        BEGIN
            RAISE EXCEPTION 'machine_raw_envelopes are immutable'
                USING ERRCODE = '55000';
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_machine_raw_envelope_immutable
        BEFORE UPDATE ON machine_raw_envelopes
        FOR EACH ROW EXECUTE FUNCTION reject_machine_raw_envelope_update()
        """
    )
    for table in tenant_tables(op.get_bind()):
        if table.name in _TABLES:
            for statement in install_statements(table):
                op.execute(statement)


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_machine_raw_envelope_immutable ON machine_raw_envelopes")
    op.execute("DROP FUNCTION IF EXISTS reject_machine_raw_envelope_update()")
    op.drop_table("machine_raw_envelopes")
    op.drop_table("machine_intake_sources")
