"""Add React app workspaces.

Revision ID: 0415
Revises: 0414
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0415"
down_revision = "0414"
branch_labels = None
depends_on = None

_TABLE = "app_workspaces"
_SEED_KINDS = (
    "'document', 'document_workspace', 'network', 'qualitative', 'notebook', "
    "'transform', 'spreadsheet', 'analysis_workspace', 'geographic', 'operations', "
    "'ontology', 'app', 'publication', 'bi_workspace', 'workflow_automation'"
)
_SEED_KINDS_DOWN = _SEED_KINDS.replace("'ontology', 'app'", "'ontology'")
_SNAPSHOT_KINDS = (
    "'network', 'qualitative', 'notebook', 'publication', 'document_workspace', "
    "'transform', 'spreadsheet', 'analysis_workspace', 'geographic', "
    "'workflow_automation', 'operations', 'ontology', 'app'"
)
_SNAPSHOT_KINDS_DOWN = _SNAPSHOT_KINDS.replace(", 'app'", "")
_TAB_KINDS = _SEED_KINDS
_TAB_KINDS_DOWN = _SEED_KINDS_DOWN


def _replace_check(table: str, name: str, condition: str) -> None:
    inspector = sa.inspect(op.get_bind())
    if name in {item["name"] for item in inspector.get_check_constraints(table)}:
        op.drop_constraint(name, table, type_="check")
    op.create_check_constraint(name, table, condition)


def upgrade() -> None:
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
        sa.Column(
            "project_branch_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("project_branches.id", ondelete="CASCADE"),
            nullable=True,
        ),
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
            "source_files",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "dependencies",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("revision", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column(
            "created_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.CheckConstraint("revision >= 1", name="ck_app_workspaces_revision_positive"),
    )
    for column in (
        "tenant_id",
        "project_branch_id",
        "archived_at",
        "project_id",
        "name",
        "created_by",
    ):
        op.create_index(f"ix_app_workspaces_{column}", _TABLE, [column])

    op.execute(
        """
        CREATE TRIGGER trg_app_workspaces_provenance_guard
        BEFORE UPDATE OF source_files, dependencies
        ON app_workspaces
        FOR EACH ROW
        EXECUTE FUNCTION lodge_require_provenance_operation('app_workspace', 'id')
        """
    )
    _replace_check(
        "conversations",
        "ck_conversations_seeded_workspace_kind",
        f"seeded_workspace_kind IS NULL OR seeded_workspace_kind IN ({_SEED_KINDS})",
    )
    _replace_check(
        "workspace_snapshots",
        "ck_workspace_snapshots_kind",
        f"workspace_kind IN ({_SNAPSHOT_KINDS})",
    )
    _replace_check(
        "conversation_workspace_tabs",
        "ck_conversation_workspace_tabs_kind",
        f"workspace_kind IN ({_TAB_KINDS})",
    )


def downgrade() -> None:
    _replace_check(
        "conversation_workspace_tabs",
        "ck_conversation_workspace_tabs_kind",
        f"workspace_kind IN ({_TAB_KINDS_DOWN})",
    )
    _replace_check(
        "workspace_snapshots",
        "ck_workspace_snapshots_kind",
        f"workspace_kind IN ({_SNAPSHOT_KINDS_DOWN})",
    )
    _replace_check(
        "conversations",
        "ck_conversations_seeded_workspace_kind",
        f"seeded_workspace_kind IS NULL OR seeded_workspace_kind IN ({_SEED_KINDS_DOWN})",
    )
    op.drop_table(_TABLE)
