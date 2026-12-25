"""conversation_workspace_tabs + conversations.active_tab_id

Revision ID: 0166
Revises: 0165
Create Date: 2026-05-04 00:00:00.000000

Lays the foundation for tabbed workspaces inside a single conversation.
Today a conversation has exactly one ``current_workspace_kind`` +
``current_workspace_id`` pointer (introduced in 0034, widened in
0133/0163). This migration adds, alongside that pointer, an ordered
list of open tabs and a nullable ``active_tab_id`` pointer on
conversations.

This migration is **strictly additive** — the old single-pointer
columns stay in place. A separate cutover migration owns their
removal after every reader has migrated to tabs.

Why a per-row tabs table over a JSONB column on conversations:
- ``workspace_snapshots`` already keys on ``(workspace_kind,
  workspace_id, ...)``; querying "tabs touching workspace X" is a
  join, not a JSONB scan.
- Per-tab rows give us a natural place to add per-tab UI state later
  (last-seen-snapshot id, custom label) without a JSON rewrite.
- We get FKs and check constraints.

Soft-delete via ``closed_at`` lets the same workspace re-enter the
conversation later without a fresh row, and preserves the state needed
for recently closed tab surfaces without a separate audit log.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0166"
down_revision: Union[str, None] = "0165"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


# Mirrors the eight kinds allowed by 0163's
# ``ck_conversations_current_workspace_kind``. Keep them in lockstep:
# any future widening should land in one migration that bumps both
# constraints together.
_TAB_KINDS_SQL = (
    "('document', 'document_workspace', 'network', 'qualitative', 'notebook', "
    "'transform', 'spreadsheet', 'publication')"
)


def _has_table(name: str) -> bool:
    bind = op.get_bind()
    return sa.inspect(bind).has_table(name)


def upgrade() -> None:
    if not _has_table("conversation_workspace_tabs"):
        op.create_table(
            "conversation_workspace_tabs",
            sa.Column("id", sa.Uuid(), primary_key=True),
            sa.Column(
                "conversation_id",
                sa.Uuid(),
                sa.ForeignKey("conversations.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("position", sa.Integer(), nullable=False),
            sa.Column("workspace_kind", sa.String(length=32), nullable=False),
            # No FK on workspace_id: the target table depends on
            # workspace_kind. Same polymorphic pattern as
            # workspace_snapshots.
            sa.Column("workspace_id", sa.Uuid(), nullable=False),
            sa.Column(
                "opened_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.text("now()"),
            ),
            sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
            sa.CheckConstraint(
                f"workspace_kind IN {_TAB_KINDS_SQL}",
                name="ck_conversation_workspace_tabs_kind",
            ),
        )
        # Hot path: every prompt build reads "the open tabs for this
        # conversation," in position order. Partial index keeps the
        # working set small (closed rows are cold).
        op.create_index(
            "ix_conversation_workspace_tabs_open",
            "conversation_workspace_tabs",
            ["conversation_id", "position"],
            postgresql_where=sa.text("closed_at IS NULL"),
        )
        # Position uniqueness within a conversation, ignoring closed
        # rows so the slot becomes reusable. Without the partial
        # predicate, a soft-closed row would block reopening at the
        # same slot.
        op.create_index(
            "uq_conversation_workspace_tabs_position",
            "conversation_workspace_tabs",
            ["conversation_id", "position"],
            unique=True,
            postgresql_where=sa.text("closed_at IS NULL"),
        )
        # Idempotent reopen: the same workspace can be open in a
        # conversation at most once. POST /tabs against a workspace
        # that's already open returns the existing row.
        op.create_index(
            "uq_conversation_workspace_tabs_workspace",
            "conversation_workspace_tabs",
            ["conversation_id", "workspace_kind", "workspace_id"],
            unique=True,
            postgresql_where=sa.text("closed_at IS NULL"),
        )
        # Reverse lookup for the conversations sidebar filter "this
        # workspace appears in which conversations?" Replaces the
        # current_workspace_id index for that purpose without removing it.
        op.create_index(
            "ix_conversation_workspace_tabs_workspace_id",
            "conversation_workspace_tabs",
            ["workspace_id"],
        )

    # active_tab_id is a scalar pointer rather than an is_active flag
    # on the tabs table. Application-enforced "exactly one active per
    # conversation" boolean would drift under concurrent writes;
    # ON DELETE SET NULL gives the FK self-cleaning semantics when the
    # active tab is removed. The frontend then picks a fallback (the
    # tab the closed one's position now points at, or null).
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_columns = {c["name"] for c in inspector.get_columns("conversations")}
    if "active_tab_id" not in existing_columns:
        op.add_column(
            "conversations",
            sa.Column("active_tab_id", sa.Uuid(), nullable=True),
        )
        op.create_foreign_key(
            "fk_conversations_active_tab_id",
            "conversations",
            "conversation_workspace_tabs",
            ["active_tab_id"],
            ["id"],
            ondelete="SET NULL",
        )
        # CREATE INDEX CONCURRENTLY can't run inside a transaction;
        # autocommit_block commits the column + FK above and issues
        # the index build in its own implicit transaction so writers
        # to ``conversations`` aren't blocked while the index builds.
        # Mirrors the pattern in 0035 / 0039.
        with op.get_context().autocommit_block():
            op.create_index(
                "ix_conversations_active_tab_id",
                "conversations",
                ["active_tab_id"],
                postgresql_concurrently=True,
                if_not_exists=True,
            )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_columns = {c["name"] for c in inspector.get_columns("conversations")}

    if "active_tab_id" in existing_columns:
        with op.get_context().autocommit_block():
            op.drop_index(
                "ix_conversations_active_tab_id",
                table_name="conversations",
                postgresql_concurrently=True,
                if_exists=True,
            )
        op.drop_constraint(
            "fk_conversations_active_tab_id",
            "conversations",
            type_="foreignkey",
        )
        op.drop_column("conversations", "active_tab_id")

    if _has_table("conversation_workspace_tabs"):
        op.drop_index(
            "ix_conversation_workspace_tabs_workspace_id",
            table_name="conversation_workspace_tabs",
        )
        op.drop_index(
            "uq_conversation_workspace_tabs_workspace",
            table_name="conversation_workspace_tabs",
        )
        op.drop_index(
            "uq_conversation_workspace_tabs_position",
            table_name="conversation_workspace_tabs",
        )
        op.drop_index(
            "ix_conversation_workspace_tabs_open",
            table_name="conversation_workspace_tabs",
        )
        op.drop_table("conversation_workspace_tabs")
