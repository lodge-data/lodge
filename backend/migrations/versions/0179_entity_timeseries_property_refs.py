"""create entity_timeseries_property_refs.

Revision ID: 0179
Revises: 0178
Create Date: 2026-05-09 02:00:00.000000

Adds the table that backs the ``time_series`` aggregation mode:
per-Entity pointers into a DataTable's (timestamp_column,
value_column) pair so a coin's price history doesn't have to be
exploded into millions of Entity rows.

Why a separate table instead of a JSONB blob on Entity:
- Per-property cardinality is bounded (one row per (entity,
  property), regardless of how many time-series points the source
  table holds), so a relational shape is cheap.
- The hot read path is "for this entity, give me this property's
  time series between t1 and t2." Indexing (entity_id,
  property_name) is the obvious shape.
- Re-materialization needs to find every ref pointing at a given
  mapping (when the mapping config changes) or DataTable (when it's
  archived). Adding b-tree indexes for those is straightforward;
  walking JSONB on Entity rows would be a sequential scan.

CASCADE on the FKs reflects ownership: archive a mapping (or its
materialization run, or the source DataTable, or the entity itself)
and the orphan refs go with it. The materializer rewrites refs on
every run, so losing them on cascade is recoverable.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision: str = "0179"
down_revision: Union[str, None] = "0178"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "entity_timeseries_property_refs",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("tenant_id", UUID(as_uuid=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "project_id",
            UUID(as_uuid=True),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "entity_id",
            UUID(as_uuid=True),
            sa.ForeignKey("entities.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "mapping_id",
            UUID(as_uuid=True),
            sa.ForeignKey("tabular_ontology_mappings.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "materialization_run_id",
            UUID(as_uuid=True),
            sa.ForeignKey("tabular_ontology_materialization_runs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "datatable_id",
            UUID(as_uuid=True),
            sa.ForeignKey("data_tables.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("property_name", sa.String(length=128), nullable=False),
        sa.Column("timestamp_column", sa.String(length=128), nullable=False),
        sa.Column("value_column", sa.String(length=128), nullable=False),
        sa.Column("value_type", sa.String(length=32), nullable=False),
        sa.Column("identity_filter", JSONB, nullable=False, server_default="{}"),
    )
    # Unique on (entity_id, property_name) -- not leading with
    # tenant_id. Postgres treats NULL as distinct in unique indexes
    # by default, so a leading nullable tenant_id would silently
    # let duplicate (entity, property) rows accumulate for sysadmin
    # / pre-Phase-15 rows. The read path's ``.one_or_none()`` would
    # then raise. entity_id is already tenant-scoped via its FK.
    op.create_index(
        "ix_entity_ts_refs_entity_property",
        "entity_timeseries_property_refs",
        ["entity_id", "property_name"],
        unique=True,
    )
    op.create_index(
        "ix_entity_ts_refs_mapping",
        "entity_timeseries_property_refs",
        ["mapping_id"],
    )
    op.create_index(
        "ix_entity_ts_refs_datatable",
        "entity_timeseries_property_refs",
        ["datatable_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_entity_ts_refs_datatable", table_name="entity_timeseries_property_refs")
    op.drop_index("ix_entity_ts_refs_mapping", table_name="entity_timeseries_property_refs")
    op.drop_index("ix_entity_ts_refs_entity_property", table_name="entity_timeseries_property_refs")
    op.drop_table("entity_timeseries_property_refs")
