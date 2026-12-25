"""tighten pinned_asset_version_id FK to ON DELETE RESTRICT

Revision ID: 0096
Revises: 0095
Create Date: 2026-04-27 11:30:00.000000

The original FK for ``pinned_asset_version_id`` used
``ON DELETE SET NULL`` so that a deleted ``asset_versions`` row would
silently un-pin every publication anchored to it. That breaks the
citation contract: a reader following a DOI to "Version 3, retrieved
2026-04-19" would get back a publication with no version pin and no
indication that the version it referenced ever existed.

RESTRICT pushes the conflict back at the operator: deleting a pinned
version fails with an integrity error, forcing them to either rescind
the publication or unpin it explicitly. There is no equivalent
recovery once a SET NULL has wiped the link — the audit trail records
"version deleted" but no record-level "publication unpinned at
2026-XX-XX".

Existing rows: no data change. Only the constraint behavior on future
deletes shifts; rows with NULL ``pinned_asset_version_id`` are
unaffected.
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0096"
down_revision: Union[str, None] = "0095"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_constraint(
        "fk_published_datasets_pinned_asset_version_id",
        "published_datasets",
        type_="foreignkey",
    )
    op.create_foreign_key(
        "fk_published_datasets_pinned_asset_version_id",
        "published_datasets",
        "asset_versions",
        ["pinned_asset_version_id"],
        ["id"],
        ondelete="RESTRICT",
    )


def downgrade() -> None:
    op.drop_constraint(
        "fk_published_datasets_pinned_asset_version_id",
        "published_datasets",
        type_="foreignkey",
    )
    op.create_foreign_key(
        "fk_published_datasets_pinned_asset_version_id",
        "published_datasets",
        "asset_versions",
        ["pinned_asset_version_id"],
        ["id"],
        ondelete="SET NULL",
    )
