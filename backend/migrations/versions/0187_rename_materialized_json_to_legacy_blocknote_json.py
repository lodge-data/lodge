"""rename document_workspaces.materialized_json to legacy_blocknote_json

Revision ID: 0187
Revises: 0186
Create Date: 2026-05-11 17:00:00.000000

Post-cutover cleanup. After the BlockNote → LibreOffice port shipped
(iters 1-13), the ``materialized_json`` column on ``document_workspaces``
became orphaned legacy data: nothing writes to it anymore (the docx
blob is the source of truth, ``materialized_text`` is the indexer
cache), and the only readers are historical-snapshot restore paths and
the kill-switch posture.

Rename rather than drop:

- The data is small (BlockNote document JSON, ~few KB per workspace),
  cheap to keep on disk, and gives an emergency recovery path if any
  pre-cutover content turns out to need re-extraction beyond what
  pandoc / materialized_text preserved.
- ``asset_versions.snapshot`` rows captured before the cutover already
  carry this field with the old key; restore code keeps reading
  ``snap.get("materialized_json")`` from those historical snapshots and
  writing it into the renamed column for fidelity.
- ``legacy_blocknote_json`` is a more honest name: future readers see
  at a glance that this is dead data, not the live JSON they should be
  consulting.

The CollabDocument table has a separately-named ``materialized_json``
column for its realtime materialization role — that one is untouched
because it's still alive for spreadsheet / transform / geographic /
qualitative collab paths.

Downgrade restores the original name. No data is lost in either
direction since the operation is a metadata-only rename.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0187"
down_revision: Union[str, None] = "0186"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_column(table: str, column: str) -> bool:
    inspector = sa.inspect(op.get_bind())
    return column in {c["name"] for c in inspector.get_columns(table)}


def upgrade() -> None:
    if _has_column("document_workspaces", "materialized_json") and not _has_column(
        "document_workspaces", "legacy_blocknote_json"
    ):
        op.alter_column(
            "document_workspaces",
            "materialized_json",
            new_column_name="legacy_blocknote_json",
        )


def downgrade() -> None:
    if _has_column("document_workspaces", "legacy_blocknote_json") and not _has_column(
        "document_workspaces", "materialized_json"
    ):
        op.alter_column(
            "document_workspaces",
            "legacy_blocknote_json",
            new_column_name="materialized_json",
        )
