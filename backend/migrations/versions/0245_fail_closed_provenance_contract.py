"""add fail-closed provenance operation contract

Revision ID: 0245
Revises: 0244
Create Date: 2026-06-01
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0245"
down_revision = "0244"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "asset_provenance_operations",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("asset_kind", sa.String(length=64), nullable=False),
        sa.Column("asset_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("operation_type", sa.String(length=64), nullable=False),
        sa.Column("origin_class", sa.String(length=64), nullable=False),
        sa.Column("emitter_kind", sa.String(length=32), nullable=False),
        sa.Column("actor_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("model_id", sa.String(length=128), nullable=True),
        sa.Column("conversation_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("tool_name", sa.String(length=128), nullable=True),
        sa.Column("run_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "source_refs",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "metadata_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["actor_user_id"], ["users.id"]),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    for column in (
        "tenant_id",
        "project_id",
        "asset_kind",
        "asset_id",
        "operation_type",
        "origin_class",
        "emitter_kind",
        "actor_user_id",
        "model_id",
        "conversation_id",
        "tool_name",
        "run_id",
    ):
        op.create_index(
            f"ix_asset_provenance_operations_{column}",
            "asset_provenance_operations",
            [column],
        )

    op.create_table(
        "asset_unit_provenance",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("asset_kind", sa.String(length=64), nullable=False),
        sa.Column("asset_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("unit_key", sa.Text(), nullable=False),
        sa.Column(
            "locator",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("origin_class", sa.String(length=64), nullable=False),
        sa.Column("operation_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("edge_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("source_asset_kind", sa.String(length=64), nullable=True),
        sa.Column("source_asset_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("source_locator", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.ForeignKeyConstraint(["edge_id"], ["asset_edges.id"]),
        sa.ForeignKeyConstraint(["operation_id"], ["asset_provenance_operations.id"]),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    for column in (
        "tenant_id",
        "project_id",
        "asset_kind",
        "asset_id",
        "unit_key",
        "origin_class",
        "operation_id",
        "edge_id",
        "source_asset_kind",
        "source_asset_id",
    ):
        op.create_index(f"ix_asset_unit_provenance_{column}", "asset_unit_provenance", [column])
    op.create_index(
        "ux_asset_unit_provenance_current_key",
        "asset_unit_provenance",
        [
            sa.text("COALESCE(tenant_id, '00000000-0000-0000-0000-000000000000'::uuid)"),
            "asset_kind",
            "asset_id",
            "unit_key",
        ],
        unique=True,
    )

    op.execute(
        """
CREATE OR REPLACE FUNCTION lodge_require_provenance_operation()
RETURNS trigger AS $$
DECLARE
    operation_id_text text;
    target_asset_id uuid;
    op_record asset_provenance_operations%ROWTYPE;
BEGIN
    operation_id_text := current_setting('lodge.provenance_operation_id', true);
    IF operation_id_text IS NULL OR operation_id_text = '' THEN
        RAISE EXCEPTION 'missing provenance operation for %.%', TG_TABLE_SCHEMA, TG_TABLE_NAME
            USING ERRCODE = '23514';
    END IF;

    target_asset_id := (to_jsonb(NEW)->>TG_ARGV[1])::uuid;
    SELECT * INTO op_record
    FROM asset_provenance_operations
    WHERE id = operation_id_text::uuid;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'provenance operation % does not exist', operation_id_text
            USING ERRCODE = '23514';
    END IF;

    IF op_record.asset_kind <> TG_ARGV[0] OR op_record.asset_id <> target_asset_id THEN
        RAISE EXCEPTION 'provenance operation % does not match %.%', operation_id_text,
            TG_TABLE_SCHEMA, TG_TABLE_NAME
            USING ERRCODE = '23514';
    END IF;

    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
"""
    )
    op.execute(
        """
CREATE TRIGGER trg_document_workspaces_provenance_guard
BEFORE UPDATE OF materialized_text, legacy_blocknote_json, settings_json, blob_key, blob_etag,
    format, size_bytes
ON document_workspaces
FOR EACH ROW
EXECUTE FUNCTION lodge_require_provenance_operation('document_workspace', 'id');
"""
    )
    op.execute(
        """
CREATE TRIGGER trg_spreadsheet_workspaces_provenance_guard
BEFORE UPDATE OF state_json
ON spreadsheet_workspaces
FOR EACH ROW
EXECUTE FUNCTION lodge_require_provenance_operation('spreadsheet_workspace', 'id');

CREATE TRIGGER trg_geographic_workspaces_provenance_guard
BEFORE UPDATE OF settings_json
ON geographic_workspaces
FOR EACH ROW
EXECUTE FUNCTION lodge_require_provenance_operation('geographic_workspace', 'id');

CREATE TRIGGER trg_network_workspaces_provenance_guard
BEFORE UPDATE OF settings_json
ON network_workspaces
FOR EACH ROW
EXECUTE FUNCTION lodge_require_provenance_operation('network_workspace', 'id');

CREATE TRIGGER trg_analysis_workspaces_provenance_guard
BEFORE UPDATE OF state_json
ON analysis_workspaces
FOR EACH ROW
EXECUTE FUNCTION lodge_require_provenance_operation('analysis_workspace', 'id');

CREATE TRIGGER trg_superset_dashboard_workspaces_provenance_guard
BEFORE UPDATE OF state_json
ON superset_dashboard_workspaces
FOR EACH ROW
EXECUTE FUNCTION lodge_require_provenance_operation('superset_dashboard_workspace', 'id');

CREATE TRIGGER trg_qualitative_workspaces_provenance_guard
BEFORE UPDATE OF settings_json
ON qualitative_workspaces
FOR EACH ROW
EXECUTE FUNCTION lodge_require_provenance_operation('qualitative_workspace', 'id');

CREATE TRIGGER trg_transforms_provenance_guard
BEFORE UPDATE OF source_code, operation_kind, operation_config, inputs
ON transforms
FOR EACH ROW
EXECUTE FUNCTION lodge_require_provenance_operation('transform', 'id');
"""
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_transforms_provenance_guard ON transforms")
    op.execute(
        "DROP TRIGGER IF EXISTS trg_qualitative_workspaces_provenance_guard "
        "ON qualitative_workspaces"
    )
    op.execute(
        "DROP TRIGGER IF EXISTS trg_superset_dashboard_workspaces_provenance_guard "
        "ON superset_dashboard_workspaces"
    )
    op.execute(
        "DROP TRIGGER IF EXISTS trg_analysis_workspaces_provenance_guard ON analysis_workspaces"
    )
    op.execute(
        "DROP TRIGGER IF EXISTS trg_network_workspaces_provenance_guard ON network_workspaces"
    )
    op.execute(
        "DROP TRIGGER IF EXISTS trg_geographic_workspaces_provenance_guard "
        "ON geographic_workspaces"
    )
    op.execute(
        "DROP TRIGGER IF EXISTS trg_spreadsheet_workspaces_provenance_guard "
        "ON spreadsheet_workspaces"
    )
    op.execute(
        "DROP TRIGGER IF EXISTS trg_document_workspaces_provenance_guard ON document_workspaces"
    )
    op.execute("DROP FUNCTION IF EXISTS lodge_require_provenance_operation()")
    op.drop_index("ux_asset_unit_provenance_current_key", table_name="asset_unit_provenance")
    for column in (
        "source_asset_id",
        "source_asset_kind",
        "edge_id",
        "operation_id",
        "origin_class",
        "unit_key",
        "asset_id",
        "asset_kind",
        "project_id",
        "tenant_id",
    ):
        op.drop_index(f"ix_asset_unit_provenance_{column}", table_name="asset_unit_provenance")
    op.drop_table("asset_unit_provenance")
    for column in (
        "run_id",
        "tool_name",
        "conversation_id",
        "model_id",
        "actor_user_id",
        "emitter_kind",
        "origin_class",
        "operation_type",
        "asset_id",
        "asset_kind",
        "project_id",
        "tenant_id",
    ):
        op.drop_index(
            f"ix_asset_provenance_operations_{column}",
            table_name="asset_provenance_operations",
        )
    op.drop_table("asset_provenance_operations")
