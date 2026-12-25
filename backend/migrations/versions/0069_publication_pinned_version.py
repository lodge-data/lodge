"""pin published_datasets to an asset_version

Revision ID: 0069
Revises: 0068
Create Date: 2026-04-19 19:40:00.000000

Citation-stable snapshots: at publish time we create an
:class:`AssetVersion` row for the source asset (when a per-kind
recorder exists) and record its id here. The publication's
``payload`` already freezes the published shape, but the pin
gives citations a human-visible version number + captured-at
timestamp so a reader following a DOI can see "Version 3,
retrieved 2026-04-19" rather than wondering whether the source
has changed since.

Both columns are nullable — source types that lack a snapshot
recorder (network, data_analysis in the current build) leave
them NULL, and the publication remains valid since the payload
is self-contained.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0069"
down_revision: Union[str, None] = "0068"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "published_datasets",
        sa.Column(
            "pinned_asset_version_id",
            sa.dialects.postgresql.UUID(as_uuid=True),
            nullable=True,
        ),
    )
    op.add_column(
        "published_datasets",
        sa.Column("pinned_asset_kind", sa.String(length=64), nullable=True),
    )
    op.create_foreign_key(
        "fk_published_datasets_pinned_asset_version_id",
        "published_datasets",
        "asset_versions",
        ["pinned_asset_version_id"],
        ["id"],
        # ON DELETE SET NULL: if the version row is later removed
        # (e.g. project deletion cascade), the publication survives
        # in an un-pinned state rather than disappearing. Payload
        # is self-contained so no citation data is lost.
        ondelete="SET NULL",
    )
    # Index matches ``Field(index=True)`` on the model. Covers the
    # reverse lookup "which publications anchor to this version"
    # without a full scan.
    op.create_index(
        "ix_published_datasets_pinned_asset_version_id",
        "published_datasets",
        ["pinned_asset_version_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_published_datasets_pinned_asset_version_id",
        table_name="published_datasets",
    )
    op.drop_constraint(
        "fk_published_datasets_pinned_asset_version_id",
        "published_datasets",
        type_="foreignkey",
    )
    op.drop_column("published_datasets", "pinned_asset_kind")
    op.drop_column("published_datasets", "pinned_asset_version_id")
