"""conversation current-workspace pointer + snapshot backfill

Revision ID: 0034
Revises: 0033
Create Date: 2026-04-18 00:00:00.000000

Two related moves:

1. Replace the implicit "which workspace is this chat focused on"
   signal that lived inside ``Message.metadata_json.workspace_state``
   with explicit ``current_workspace_kind`` + ``current_workspace_id``
   columns on ``conversations``.

2. Backfill ``workspace_snapshots`` from the existing per-message
   ``workspace_state.history`` arrays so the move to workspace-owned
   arrow history doesn't lose any history users accumulated
   before this ships.

Message-metadata writes continue because the agent streaming loop
reads the latest snapshot from there to build workspace context.
"""

from __future__ import annotations

import json
import logging
import uuid
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0034"
down_revision: Union[str, None] = "0033"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

logger = logging.getLogger(__name__)


# Per-kind extractor for the (kind, id) pointer that lives inside a
# serialized workspace snapshot. Mirrors the frontend's
# ``workspaceRefFromState`` so the DB-resident pointer reads the same
# way as the in-memory one.
def _extract_ref(ws_type, data):
    if not isinstance(data, dict):
        return None, None
    if ws_type == "network":
        raw = data.get("workspace_id") or data.get("networkWorkspaceId")
        return ("network", raw) if raw else (None, None)
    if ws_type == "qualitative":
        raw = data.get("workspaceId") or data.get("workspace_id")
        return ("qualitative", raw) if raw else (None, None)
    if ws_type == "data_analysis":
        raw = data.get("notebook_id") or data.get("notebookId")
        return ("notebook", raw) if raw else (None, None)
    return None, None


def _coerce_uuid(raw):
    if raw is None:
        return None
    if isinstance(raw, uuid.UUID):
        return raw
    try:
        return uuid.UUID(str(raw))
    except (ValueError, AttributeError, TypeError):
        return None


def upgrade() -> None:
    op.add_column(
        "conversations",
        sa.Column("current_workspace_kind", sa.String(length=32), nullable=True),
    )
    op.add_column(
        "conversations",
        sa.Column("current_workspace_id", sa.Uuid(), nullable=True),
    )
    op.create_index(
        "ix_conversations_current_workspace_id",
        "conversations",
        ["current_workspace_id"],
    )
    op.create_check_constraint(
        "ck_conversations_current_workspace_kind",
        "conversations",
        "current_workspace_kind IS NULL OR "
        "current_workspace_kind IN ('network', 'qualitative', 'notebook', 'publication')",
    )

    bind = op.get_bind()

    # --- Pass 1: populate conversations.current_workspace_{kind,id} ---
    #
    # Source: latest assistant message per conversation whose
    # ``metadata_json.workspace_state`` has a resolvable (kind, id).
    # Conversations without such a message stay NULL — their state is
    # unknown and the frontend falls back to "no workspace open".
    latest_rows = bind.execute(
        sa.text(
            """
            SELECT DISTINCT ON (m.conversation_id)
                m.conversation_id,
                m.metadata
            FROM messages m
            WHERE m.role = 'assistant'
              AND m.metadata IS NOT NULL
              AND m.metadata::jsonb ? 'workspace_state'
            ORDER BY m.conversation_id, m.created_at DESC
            """
        )
    ).fetchall()

    for conv_id, metadata in latest_rows:
        try:
            if isinstance(metadata, str):
                metadata = json.loads(metadata)
            ws = (metadata or {}).get("workspace_state")
            if not isinstance(ws, dict):
                continue
            ws_type = ws.get("workspaceType")
            ws_data = ws.get("workspaceData")
            kind, raw_id = _extract_ref(ws_type, ws_data)
            ws_id = _coerce_uuid(raw_id)
            if kind and ws_id:
                bind.execute(
                    sa.text(
                        """
                        UPDATE conversations
                        SET current_workspace_kind = :kind,
                            current_workspace_id   = :ws_id
                        WHERE id = :conv_id
                        """
                    ),
                    {"kind": kind, "ws_id": ws_id, "conv_id": conv_id},
                )
        except Exception as exc:
            # Best-effort backfill; per-row failures shouldn't block
            # the whole migration. Log and move on.
            logger.warning(
                "current_workspace backfill skipped conversation %s: %s",
                conv_id,
                exc,
            )

    # --- Pass 2: backfill workspace_snapshots from message history ---
    #
    # We only iterate the latest assistant message per conversation
    # (same set as above) because earlier messages' histories are
    # subsets of later ones — the last message holds the full
    # chronological stack. One workspace_snapshots row per history
    # entry, timestamped from the message's created_at plus an
    # index-based offset so rows sort deterministically.
    history_rows = bind.execute(
        sa.text(
            """
            SELECT DISTINCT ON (m.conversation_id)
                m.id            AS msg_id,
                m.conversation_id,
                m.created_at,
                m.metadata
            FROM messages m
            WHERE m.role = 'assistant'
              AND m.metadata IS NOT NULL
              AND m.metadata::jsonb ? 'workspace_state'
            ORDER BY m.conversation_id, m.created_at DESC
            """
        )
    ).fetchall()

    for msg_id, conv_id, created_at, metadata in history_rows:
        try:
            if isinstance(metadata, str):
                metadata = json.loads(metadata)
            ws = (metadata or {}).get("workspace_state")
            if not isinstance(ws, dict):
                continue
            history = ws.get("history")
            if not isinstance(history, list):
                continue
            for idx, entry in enumerate(history):
                if not isinstance(entry, dict):
                    continue
                entry_type = entry.get("workspaceType")
                entry_data = entry.get("workspaceData")
                if entry_type not in ("network", "qualitative", "data_analysis"):
                    continue
                kind, raw_id = _extract_ref(entry_type, entry_data)
                ws_id = _coerce_uuid(raw_id)
                if not (kind and ws_id and isinstance(entry_data, dict)):
                    continue
                bind.execute(
                    sa.text(
                        """
                        INSERT INTO workspace_snapshots (
                            id, workspace_kind, workspace_id, state,
                            conversation_id, message_id, created_at
                        ) VALUES (
                            gen_random_uuid(),
                            :kind,
                            :ws_id,
                            CAST(:state AS jsonb),
                            :conv_id,
                            :msg_id,
                            :created_at + (:idx * interval '1 millisecond')
                        )
                        """
                    ),
                    {
                        "kind": kind,
                        "ws_id": ws_id,
                        "state": json.dumps(entry_data),
                        "conv_id": conv_id,
                        "msg_id": msg_id,
                        "created_at": created_at,
                        "idx": idx,
                    },
                )
        except Exception as exc:
            logger.warning(
                "workspace_snapshots backfill skipped message %s: %s",
                msg_id,
                exc,
            )


def downgrade() -> None:
    # The snapshot backfill is one-way — we can't tell which rows came
    # from the backfill vs from new writes post-migration. Drop only
    # the pointer columns; operators who really want the old shape back
    # can truncate workspace_snapshots manually.
    op.drop_constraint(
        "ck_conversations_current_workspace_kind",
        "conversations",
        type_="check",
    )
    op.drop_index(
        "ix_conversations_current_workspace_id",
        table_name="conversations",
    )
    op.drop_column("conversations", "current_workspace_id")
    op.drop_column("conversations", "current_workspace_kind")
