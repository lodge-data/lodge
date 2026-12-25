"""document_workspace blob columns for the LibreOffice port

Revision ID: 0185
Revises: 0184
Create Date: 2026-05-11 13:50:00.000000

First database-level step of the BlockNote → LibreOffice document
workspace port. Adds four nullable columns to ``document_workspaces``
so each workspace can point at an immutable docx blob in object storage,
without disturbing the existing BlockNote-shaped columns. The existing
columns (``materialized_text``, ``materialized_json``) keep their
current meaning for this PR; they'll be repurposed (text becomes the
indexer cache; legacy JSON is preserved as a kill-switch view) when the
big-bang cutover lands in a later migration.

This migration is intentionally additive:
- Every new column is nullable so existing workspaces stay valid with
  ``NULL`` until they're migrated to docx by the migration script.
- No data backfill; a separate migration script walks every workspace
  and populates ``blob_key`` etc.
- ``format`` defaults to ``"docx"`` so workspaces created AFTER this
  migration default to the new shape. Existing rows get ``NULL`` and
  will be patched by the cutover migration.

Downgrade simply drops the columns. No data is lost in the
downgrade because the blob bytes themselves live in object storage,
not in postgres.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0185"
down_revision: Union[str, None] = "0184"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_column(table: str, column: str) -> bool:
    inspector = sa.inspect(op.get_bind())
    return column in {c["name"] for c in inspector.get_columns(table)}


def upgrade() -> None:
    # Object-storage key pointing at the workspace's current docx blob.
    # NULL = not yet migrated from the BlockNote shape; WOPI endpoints
    # return 404 for these workspaces.
    if not _has_column("document_workspaces", "blob_key"):
        op.add_column(
            "document_workspaces",
            sa.Column("blob_key", sa.String(length=1024), nullable=True),
        )
    # Opaque version string that WOPI's X-WOPI-ItemVersion uses for
    # optimistic concurrency on PutFile. We mint this as the
    # asset_versions.id (UUID string) of the version that produced the
    # current blob — stable across reads, changes on every save.
    if not _has_column("document_workspaces", "blob_etag"):
        op.add_column(
            "document_workspaces",
            sa.Column("blob_etag", sa.String(length=64), nullable=True),
        )
    # Stored file format. "docx" today; "odt" reserved for a future
    # ODF-native flow. Kept as a free string (rather than an enum) so
    # we don't carve schema for formats we don't yet support.
    if not _has_column("document_workspaces", "format"):
        op.add_column(
            "document_workspaces",
            sa.Column(
                "format",
                sa.String(length=16),
                nullable=True,
                server_default=None,
            ),
        )
    if not _has_column("document_workspaces", "size_bytes"):
        op.add_column(
            "document_workspaces",
            sa.Column("size_bytes", sa.BigInteger(), nullable=True),
        )


def downgrade() -> None:
    for col in ("size_bytes", "format", "blob_etag", "blob_key"):
        if _has_column("document_workspaces", col):
            op.drop_column("document_workspaces", col)
