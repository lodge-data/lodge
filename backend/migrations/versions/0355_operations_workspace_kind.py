"""Add Operations workspace kind.

Revision ID: 0355
Revises: 0354
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0355"
down_revision = "0354"
branch_labels = None
depends_on = None

_SEED_WORKSPACE_KINDS = (
    "'document', 'document_workspace', 'network', 'qualitative', 'notebook', "
    "'transform', 'spreadsheet', 'analysis_workspace', 'geographic', 'operations', "
    "'publication', 'bi_workspace', 'workflow_automation'"
)
_SEED_WORKSPACE_KINDS_DOWN = (
    "'document', 'document_workspace', 'network', 'qualitative', 'notebook', "
    "'transform', 'spreadsheet', 'analysis_workspace', 'geographic', 'publication', "
    "'bi_workspace', 'workflow_automation'"
)
_SNAPSHOT_KINDS = (
    "'network', 'qualitative', 'notebook', 'publication', 'document_workspace', "
    "'transform', 'spreadsheet', 'analysis_workspace', 'geographic', "
    "'workflow_automation', 'operations'"
)
_SNAPSHOT_KINDS_DOWN = (
    "'network', 'qualitative', 'notebook', 'publication', 'document_workspace', "
    "'transform', 'spreadsheet', 'analysis_workspace', 'geographic', 'workflow_automation'"
)
_TAB_KINDS = (
    "'document', 'document_workspace', 'network', 'qualitative', 'notebook', "
    "'transform', 'spreadsheet', 'analysis_workspace', 'geographic', 'operations', "
    "'publication', 'bi_workspace', 'workflow_automation'"
)
_TAB_KINDS_DOWN = (
    "'document', 'document_workspace', 'network', 'qualitative', 'notebook', "
    "'transform', 'spreadsheet', 'analysis_workspace', 'geographic', 'publication', "
    "'bi_workspace', 'workflow_automation'"
)
_TABLE = "operations_workspaces"


def _has_table(table: str) -> bool:
    bind = op.get_bind()
    return sa.inspect(bind).has_table(table)


def _has_column(table: str, column: str) -> bool:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not inspector.has_table(table):
        return False
    return column in {c["name"] for c in inspector.get_columns(table)}


def _column_default(table: str, column: str) -> str | None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not inspector.has_table(table):
        return None
    for existing in inspector.get_columns(table):
        if existing["name"] == column:
            default = existing.get("default")
            return str(default) if default is not None else None
    return None


def _index_exists(table: str, name: str) -> bool:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not inspector.has_table(table):
        return False
    return name in {idx["name"] for idx in inspector.get_indexes(table)}


def _foreign_key_exists(table: str, name: str) -> bool:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not inspector.has_table(table):
        return False
    return name in {fk["name"] for fk in inspector.get_foreign_keys(table)}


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


def _create_index_once(name: str, table: str, columns: list[str]) -> None:
    if not _index_exists(table, name):
        op.create_index(name, table, columns)


def _create_foreign_key_once(
    name: str,
    source_table: str,
    referent_table: str,
    local_cols: list[str],
    remote_cols: list[str],
    *,
    ondelete: str,
) -> None:
    if not _foreign_key_exists(source_table, name):
        op.create_foreign_key(
            name,
            source_table,
            referent_table,
            local_cols,
            remote_cols,
            ondelete=ondelete,
        )


def _replace_check_constraint(
    table: str,
    name: str,
    condition: str,
) -> None:
    if _check_constraint_exists(table, name):
        op.drop_constraint(name, table, type_="check")
    op.create_check_constraint(name, table, condition)


def _drop_project_unique_constraints() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not inspector.has_table(_TABLE):
        return
    for constraint in inspector.get_unique_constraints(_TABLE):
        if constraint.get("column_names") == ["project_id"]:
            op.drop_constraint(constraint["name"], _TABLE, type_="unique")


def _repair_operations_workspace_table() -> None:
    if not _has_column(_TABLE, "settings_json"):
        op.add_column(
            _TABLE,
            sa.Column(
                "settings_json",
                postgresql.JSONB(),
                nullable=False,
                server_default=sa.text("'{}'::jsonb"),
            ),
        )
    else:
        op.execute(
            "UPDATE operations_workspaces "
            "SET settings_json = '{}'::jsonb "
            "WHERE settings_json IS NULL"
        )
        op.alter_column(
            _TABLE,
            "settings_json",
            existing_type=postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        )

    if not _has_column(_TABLE, "created_by"):
        op.add_column(
            _TABLE,
            sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=True),
        )
    _create_foreign_key_once(
        "operations_workspaces_created_by_fkey",
        _TABLE,
        "users",
        ["created_by"],
        ["id"],
        ondelete="SET NULL",
    )

    _create_foreign_key_once(
        "operations_workspaces_project_id_fkey",
        _TABLE,
        "projects",
        ["project_id"],
        ["id"],
        ondelete="CASCADE",
    )
    _drop_project_unique_constraints()
    if _column_default(_TABLE, "name") is not None:
        op.alter_column(
            _TABLE,
            "name",
            existing_type=sa.String(length=512),
            nullable=False,
            server_default=None,
        )

    _create_index_once("ix_operations_workspaces_archived_at", _TABLE, ["archived_at"])
    _create_index_once("ix_operations_workspaces_project_id", _TABLE, ["project_id"])
    _create_index_once("ix_operations_workspaces_tenant_id", _TABLE, ["tenant_id"])
    _create_index_once("ix_operations_workspaces_name", _TABLE, ["name"])
    _create_index_once("ix_operations_workspaces_created_by", _TABLE, ["created_by"])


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
    _repair_operations_workspace_table()
    op.execute(
        """
        DROP TRIGGER IF EXISTS trg_operations_workspaces_provenance_guard
        ON operations_workspaces;
        CREATE TRIGGER trg_operations_workspaces_provenance_guard
        BEFORE UPDATE OF settings_json
        ON operations_workspaces
        FOR EACH ROW
        EXECUTE FUNCTION lodge_require_provenance_operation('operations_workspace', 'id');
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
            "DROP TRIGGER IF EXISTS trg_operations_workspaces_provenance_guard "
            "ON operations_workspaces"
        )
        op.drop_table(_TABLE)
