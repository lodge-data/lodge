"""Retire model workspaces while preserving deployed migration history.

Revision ID: 0487
Revises: 0486
Create Date: 2026-08-26 22:10:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0487"
down_revision = "0486"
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
    if any(row["name"] == name for row in sa.inspect(bind).get_check_constraints(table)):
        op.drop_constraint(name, table, type_="check")
    op.execute(
        sa.text(
            f'ALTER TABLE "{table}" ADD CONSTRAINT "{name}" '
            f"CHECK ({condition}) NOT VALID"
        )
    )


def _set_constraints(*, workspace_kind: str | None) -> None:
    suffix = f", '{workspace_kind}'" if workspace_kind else ""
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
    op.execute(
        "DELETE FROM conversation_workspace_tabs "
        "WHERE workspace_kind IN ('model', 'model_studio')"
    )
    op.execute(
        "DELETE FROM workspace_snapshots WHERE workspace_kind IN ('model', 'model_studio')"
    )
    op.execute(
        "UPDATE conversations SET seeded_workspace_kind = NULL, seeded_workspace_id = NULL "
        "WHERE seeded_workspace_kind IN ('model', 'model_studio')"
    )
    _set_constraints(workspace_kind=None)


def downgrade() -> None:
    op.execute("DELETE FROM conversation_workspace_tabs WHERE workspace_kind = 'model'")
    op.execute("DELETE FROM workspace_snapshots WHERE workspace_kind = 'model'")
    op.execute(
        "UPDATE conversations SET seeded_workspace_kind = NULL, seeded_workspace_id = NULL "
        "WHERE seeded_workspace_kind = 'model'"
    )
    _set_constraints(workspace_kind="model_studio")
