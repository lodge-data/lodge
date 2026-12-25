"""Register governed models as first-class workspaces.

Revision ID: 0481
Revises: 0480
Create Date: 2026-08-26 03:30:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0481"
down_revision = "0480"
branch_labels = None
depends_on = None

_SEED_KINDS = (
    "'document', 'document_workspace', 'network', 'qualitative', 'notebook', "
    "'transform', 'spreadsheet', 'analysis_workspace', 'geographic', "
    "'publication', 'bi_workspace', 'workflow_automation', 'ontology', 'app'"
)
_SNAPSHOT_KINDS = (
    "'network', 'qualitative', 'notebook', 'publication', 'document_workspace', "
    "'transform', 'spreadsheet', 'analysis_workspace', 'geographic', "
    "'workflow_automation', 'ontology', 'app'"
)
_TAB_KINDS = (
    "'document', 'document_workspace', 'network', 'qualitative', 'notebook', "
    "'transform', 'spreadsheet', 'analysis_workspace', 'geographic', "
    "'ontology', 'publication', 'bi_workspace', 'workflow_automation', 'app'"
)


def _replace_check(table: str, name: str, condition: str) -> None:
    bind = op.get_bind()
    if any(item["name"] == name for item in sa.inspect(bind).get_check_constraints(table)):
        op.drop_constraint(name, table, type_="check")
    op.create_check_constraint(name, table, condition)


def _set_constraints(*, include_model: bool) -> None:
    suffix = ", 'model'" if include_model else ""
    _replace_check(
        "conversations",
        "ck_conversations_seeded_workspace_kind",
        f"seeded_workspace_kind IS NULL OR seeded_workspace_kind IN ({_SEED_KINDS}{suffix})",
    )
    _replace_check(
        "workspace_snapshots",
        "ck_workspace_snapshots_kind",
        f"workspace_kind IN ({_SNAPSHOT_KINDS}{suffix})",
    )
    _replace_check(
        "conversation_workspace_tabs",
        "ck_conversation_workspace_tabs_kind",
        f"workspace_kind IN ({_TAB_KINDS}{suffix})",
    )


def upgrade() -> None:
    _set_constraints(include_model=True)


def downgrade() -> None:
    bind = op.get_bind()
    for table, column in (
        ("conversation_workspace_tabs", "workspace_kind"),
        ("workspace_snapshots", "workspace_kind"),
        ("conversations", "seeded_workspace_kind"),
    ):
        count = bind.execute(
            sa.text(f'SELECT count(*) FROM "{table}" WHERE {column} = :kind'),  # noqa: S608
            {"kind": "model"},
        ).scalar_one()
        if count:
            raise RuntimeError(
                f"cannot downgrade 0481 while {table} contains {count} model workspace references"
            )
    _set_constraints(include_model=False)
