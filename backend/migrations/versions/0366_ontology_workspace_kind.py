"""Add Ontology workspace kind.

Revision ID: 0366
Revises: 0365
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0366"
down_revision = "0365"
branch_labels = None
depends_on = None

_SEED_WORKSPACE_KINDS = (
    "'document', 'document_workspace', 'network', 'qualitative', 'notebook', "
    "'transform', 'spreadsheet', 'analysis_workspace', 'geographic', 'operations', "
    "'ontology', 'publication', 'bi_workspace', 'workflow_automation'"
)
_SEED_WORKSPACE_KINDS_DOWN = (
    "'document', 'document_workspace', 'network', 'qualitative', 'notebook', "
    "'transform', 'spreadsheet', 'analysis_workspace', 'geographic', 'operations', "
    "'publication', 'bi_workspace', 'workflow_automation'"
)
_SNAPSHOT_KINDS = (
    "'network', 'qualitative', 'notebook', 'publication', 'document_workspace', "
    "'transform', 'spreadsheet', 'analysis_workspace', 'geographic', "
    "'workflow_automation', 'operations', 'ontology'"
)
_SNAPSHOT_KINDS_DOWN = (
    "'network', 'qualitative', 'notebook', 'publication', 'document_workspace', "
    "'transform', 'spreadsheet', 'analysis_workspace', 'geographic', "
    "'workflow_automation', 'operations'"
)
_TAB_KINDS = (
    "'document', 'document_workspace', 'network', 'qualitative', 'notebook', "
    "'transform', 'spreadsheet', 'analysis_workspace', 'geographic', 'operations', "
    "'ontology', 'publication', 'bi_workspace', 'workflow_automation'"
)
_TAB_KINDS_DOWN = (
    "'document', 'document_workspace', 'network', 'qualitative', 'notebook', "
    "'transform', 'spreadsheet', 'analysis_workspace', 'geographic', 'operations', "
    "'publication', 'bi_workspace', 'workflow_automation'"
)
_TABLE = "ontology_workspaces"


def _has_table(table: str) -> bool:
    bind = op.get_bind()
    return sa.inspect(bind).has_table(table)


def _check_constraint_exists(table: str, name: str) -> bool:
    bind = op.get_bind()
    return (
        bind.execute(
            sa.text(
                """
                SELECT 1
                FROM information_schema.table_constraints
                WHERE table_name = :table_name
                  AND constraint_name = :constraint_name
                  AND constraint_type = 'CHECK'
                """
            ),
            {"table_name": table, "constraint_name": name},
        ).one_or_none()
        is not None
    )


def _replace_check_constraint(table: str, name: str, condition: str) -> None:
    if _check_constraint_exists(table, name):
        op.drop_constraint(name, table, type_="check")
    op.create_check_constraint(name, table, condition)


def upgrade() -> None:
    if not _has_table(_TABLE):
        op.create_table(
            _TABLE,
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.text("now()"),
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.text("now()"),
            ),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
            sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column(
                "project_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("projects.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("name", sa.String(length=512), nullable=False),
            sa.Column("description", sa.Text(), nullable=True),
            sa.Column(
                "settings_json",
                postgresql.JSONB(),
                nullable=False,
                server_default=sa.text("'{}'::jsonb"),
            ),
            sa.Column(
                "created_by",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("users.id", ondelete="SET NULL"),
                nullable=True,
            ),
        )
        op.create_index("ix_ontology_workspaces_archived_at", _TABLE, ["archived_at"])
        op.create_index("ix_ontology_workspaces_project_id", _TABLE, ["project_id"])
        op.create_index("ix_ontology_workspaces_tenant_id", _TABLE, ["tenant_id"])
        op.create_index("ix_ontology_workspaces_name", _TABLE, ["name"])
        op.create_index("ix_ontology_workspaces_created_by", _TABLE, ["created_by"])

    op.execute(
        """
        DROP TRIGGER IF EXISTS trg_ontology_workspaces_provenance_guard
        ON ontology_workspaces;
        CREATE TRIGGER trg_ontology_workspaces_provenance_guard
        BEFORE UPDATE OF settings_json
        ON ontology_workspaces
        FOR EACH ROW
        EXECUTE FUNCTION lodge_require_provenance_operation('ontology_workspace', 'id');
        """
    )

    _replace_check_constraint(
        "conversations",
        "ck_conversations_seeded_workspace_kind",
        f"seeded_workspace_kind IS NULL OR seeded_workspace_kind IN ({_SEED_WORKSPACE_KINDS})",
    )
    _replace_check_constraint(
        "workspace_snapshots",
        "ck_workspace_snapshots_kind",
        f"workspace_kind IN ({_SNAPSHOT_KINDS})",
    )
    _replace_check_constraint(
        "conversation_workspace_tabs",
        "ck_conversation_workspace_tabs_kind",
        f"workspace_kind IN ({_TAB_KINDS})",
    )


def downgrade() -> None:
    _replace_check_constraint(
        "conversation_workspace_tabs",
        "ck_conversation_workspace_tabs_kind",
        f"workspace_kind IN ({_TAB_KINDS_DOWN})",
    )
    _replace_check_constraint(
        "workspace_snapshots",
        "ck_workspace_snapshots_kind",
        f"workspace_kind IN ({_SNAPSHOT_KINDS_DOWN})",
    )
    _replace_check_constraint(
        "conversations",
        "ck_conversations_seeded_workspace_kind",
        f"seeded_workspace_kind IS NULL OR seeded_workspace_kind IN ({_SEED_WORKSPACE_KINDS_DOWN})",
    )
    if _has_table(_TABLE):
        op.execute(
            "DROP TRIGGER IF EXISTS trg_ontology_workspaces_provenance_guard "
            "ON ontology_workspaces"
        )
        op.drop_table(_TABLE)
