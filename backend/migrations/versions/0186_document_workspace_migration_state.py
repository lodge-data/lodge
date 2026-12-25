"""document_workspace_migration_state — track per-row blocknote→docx migration

Revision ID: 0186
Revises: 0185
Create Date: 2026-05-11 14:00:00.000000

Second database-level step of the BlockNote → LibreOffice port. Adds
the tracking table the one-shot migration script
(``backend/scripts/ops/migrate_blocknote_to_docx.py``) writes to as it
walks every ``document_workspaces`` row and converts the markdown
``materialized_text`` into a docx blob.

Why a table (vs. a log file): the migration runs from inside the api
container during deploy, but the same backend is also being served by
the kernel/worker; relying on a process-local log loses progress on
container restart. A small Postgres table is durable, queryable
("how many rows are pending?"), and resumable — re-running the script
skips rows already marked ``succeeded`` and retries the ``failed``
ones with the previous error captured.

Schema:
  - ``workspace_id``  PK; one row per document_workspaces row.
  - ``status``        "pending" | "succeeded" | "failed".
  - ``path``          which conversion route was taken — "source_bytes"
                       (copied the source Document's original docx) or
                       "pandoc" (rendered markdown via pandoc).
  - ``attempted_at``  last attempt timestamp.
  - ``succeeded_at``  set only on success.
  - ``error``         short text on failure (truncated; full trace in
                       script stdout).

The table is intentionally NOT FK'd to document_workspaces — keeping
audit rows around after a workspace is archived is useful for
post-mortem analysis.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0186"
down_revision: Union[str, None] = "0185"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def upgrade() -> None:
    if _has_table("document_workspace_migration_state"):
        return
    op.create_table(
        "document_workspace_migration_state",
        sa.Column("workspace_id", sa.Uuid(), primary_key=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("path", sa.String(length=32), nullable=True),
        sa.Column(
            "attempted_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("succeeded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
    )
    # Status-filtered scans ("show me everything still pending") are
    # the only routine query. A partial index on status keeps the
    # scan tight without paying full-column index cost.
    op.create_index(
        "ix_document_workspace_migration_state_status",
        "document_workspace_migration_state",
        ["status"],
    )


def downgrade() -> None:
    if not _has_table("document_workspace_migration_state"):
        return
    op.drop_index(
        "ix_document_workspace_migration_state_status",
        table_name="document_workspace_migration_state",
    )
    op.drop_table("document_workspace_migration_state")
