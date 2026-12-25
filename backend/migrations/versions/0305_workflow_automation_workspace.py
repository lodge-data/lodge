"""Register workflow automation workspace tab kind.

Revision ID: 0281
Revises: 0280
Create Date: 2026-06-07 00:00:00.000000
"""

from __future__ import annotations

from alembic import op

revision = "0305"
down_revision = "0304"
branch_labels = None
depends_on = None

_BASE_WORKSPACE_KINDS = (
    "'network', 'qualitative', 'notebook', 'publication', "
    "'document_workspace', 'transform', 'spreadsheet', "
    "'analysis_workspace', 'geographic'"
)

_BASE_TAB_KINDS = (
    "'document', 'document_workspace', 'network', 'qualitative', "
    "'notebook', 'transform', 'spreadsheet', 'analysis_workspace', "
    "'geographic', 'publication', 'bi_workspace'"
)


def upgrade() -> None:
    op.drop_constraint(
        "ck_conversations_seeded_workspace_kind",
        "conversations",
        type_="check",
    )
    op.create_check_constraint(
        "ck_conversations_seeded_workspace_kind",
        "conversations",
        "seeded_workspace_kind IS NULL OR seeded_workspace_kind IN ("
        f"{_BASE_WORKSPACE_KINDS}, 'workflow_automation')",
    )
    op.drop_constraint(
        "ck_workspace_snapshots_kind",
        "workspace_snapshots",
        type_="check",
    )
    op.create_check_constraint(
        "ck_workspace_snapshots_kind",
        "workspace_snapshots",
        f"workspace_kind IN ({_BASE_WORKSPACE_KINDS}, 'workflow_automation')",
    )
    op.drop_constraint(
        "ck_conversation_workspace_tabs_kind",
        "conversation_workspace_tabs",
        type_="check",
    )
    op.create_check_constraint(
        "ck_conversation_workspace_tabs_kind",
        "conversation_workspace_tabs",
        f"workspace_kind IN ({_BASE_TAB_KINDS}, 'workflow_automation')",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_conversation_workspace_tabs_kind",
        "conversation_workspace_tabs",
        type_="check",
    )
    op.create_check_constraint(
        "ck_conversation_workspace_tabs_kind",
        "conversation_workspace_tabs",
        f"workspace_kind IN ({_BASE_TAB_KINDS})",
    )
    op.drop_constraint(
        "ck_workspace_snapshots_kind",
        "workspace_snapshots",
        type_="check",
    )
    op.create_check_constraint(
        "ck_workspace_snapshots_kind",
        "workspace_snapshots",
        f"workspace_kind IN ({_BASE_WORKSPACE_KINDS})",
    )
    op.drop_constraint(
        "ck_conversations_seeded_workspace_kind",
        "conversations",
        type_="check",
    )
    op.create_check_constraint(
        "ck_conversations_seeded_workspace_kind",
        "conversations",
        f"seeded_workspace_kind IS NULL OR seeded_workspace_kind IN ({_BASE_WORKSPACE_KINDS})",
    )
