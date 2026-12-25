"""Time-series refs survive an entity merge.

A merged entity legitimately carries one time-series ref PER contributing
source: merging two ``source_unique_id`` records for the same person must
keep both stints' timelines, unioned at read time. The old
``(entity_id, property_name)`` unique index made that impossible to
represent, so a merge could only ever keep one source's history.

Expand/contract, per docs/operations/zero-downtime-deploys.md: this migration ADDS the
wider index and the column it needs, and drops the narrow one only after the
wider one exists. ``identity_filter_key`` is backfilled from the existing
JSONB so pre-merge rows keep their uniqueness guarantee, and defaults to ''
so old code inserting without it still satisfies NOT NULL.

Revision ID: 0381
Revises: 0380
"""

import sqlalchemy as sa
from alembic import op

revision = "0381"
down_revision = "0380"
branch_labels = None
depends_on = None

_TABLE = "entity_timeseries_property_refs"
_OLD_INDEX = "ix_entity_ts_refs_entity_property"
_NEW_INDEX = "ix_entity_ts_refs_entity_property_source"


def upgrade() -> None:
    op.add_column(
        _TABLE,
        sa.Column(
            "identity_filter_key",
            sa.String(length=512),
            nullable=False,
            server_default="",
        ),
    )
    # Canonical text rendering of the JSONB filter: sorted keys, so two
    # writers producing the same logical filter collide as intended.
    op.execute(
        f"""
        UPDATE {_TABLE}
        SET identity_filter_key = COALESCE((
            SELECT string_agg(kv.key || '=' || kv.value, '|' ORDER BY kv.key)
            FROM jsonb_each_text(identity_filter) AS kv
        ), '')
        """
    )
    op.create_index(
        _NEW_INDEX,
        _TABLE,
        ["entity_id", "property_name", "mapping_id", "identity_filter_key"],
        unique=True,
    )
    op.drop_index(_OLD_INDEX, table_name=_TABLE)


def downgrade() -> None:
    # Recreating the narrow unique index can fail if a merge has already
    # produced multiple refs per (entity, property) -- which is exactly the
    # state this migration exists to allow. Drop the extras first, keeping
    # the oldest ref per pair, so the downgrade is deterministic rather than
    # erroring halfway.
    op.execute(
        f"""
        DELETE FROM {_TABLE} t
        USING (
            SELECT id, row_number() OVER (
                PARTITION BY entity_id, property_name ORDER BY created_at, id
            ) AS rn
            FROM {_TABLE}
        ) ranked
        WHERE t.id = ranked.id AND ranked.rn > 1
        """
    )
    op.create_index(
        _OLD_INDEX, _TABLE, ["entity_id", "property_name"], unique=True
    )
    op.drop_index(_NEW_INDEX, table_name=_TABLE)
    op.drop_column(_TABLE, "identity_filter_key")
