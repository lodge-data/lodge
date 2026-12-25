"""Cached per-project property facet summary (bounds/counts/top-values).

Backs the Main-only, policy-scoped facet cache in
``backend.modules.ontology.property_values.facet_summary``: precomputed
bounds/counts/top-values per property, refreshed by many small,
keyset-paginated chunk statements (dispatched after a Main property-index
run, after a merge, or by the periodic sweep) instead of one grouped
statement over every property, and instead of one unbounded statement per
property -- a single property can span millions of rows on a large project,
so even a per-property count needs to be chunked and resumable.

Two rows per property (``public`` / ``sensitive`` policy scope).

- ``dirty`` marks a *complete* row a write (property-index completion, a
  merge) may have invalidated. A dirty-but-complete row is still served,
  with ``computed_at`` surfaced as ``as_of``, while the sweep or refresh
  recomputes it.
- ``complete`` is false until a property's chunked scan has finished at
  least once; an incomplete row is never served (treated the same as an
  absent one -- a partial accumulator is not a stale-but-valid value, it is
  simply wrong). The ``staging_*`` columns and ``progress_cursor`` hold the
  in-flight accumulator and keyset cursor for an incomplete or
  currently-being-recomputed row; they are copied into the published
  ``count``/``min_*``/``max_*``/``top_values`` columns only when the scan
  reaches the end of the property's range, so a reader of the published
  columns never observes a partial aggregate.
- ``carrier_count``/``carrier_hash`` (public scope only) are the policy
  -carrier entity-id-set fingerprint this row was computed against: a
  timestamp cannot detect a branch merge promoting a policy-carrier entity
  whose own ``updated_at`` predates the row's ``computed_at`` (the promoted
  row keeps the branch's original timestamp), so the read path recomputes
  the live fingerprint and compares the id *set*, not a clock.
- ``dirty_generation`` protects a refresh's chunked accumulation of a
  property from a dirty-mark landing mid-pass: every dirty-marking write
  bumps it (and clears ``progress_cursor``, discarding whatever
  accumulator state existed); a refresh captures the generation when it
  starts accumulating a property and writes progress/publishes only via
  a compare-and-set on that captured value (``INSERT ... ON CONFLICT DO
  UPDATE ... WHERE dirty_generation = :captured``). A generation that has
  moved on means the accumulation is stale; the write is skipped and the
  property is left for the next pass to recompute from scratch.
- ``accumulating_generation`` (non-NULL while a pass is actively
  accumulating this row) lets a dirty-mark skip a row that is dirty but
  genuinely idle -- no row lock taken at all -- while still always
  bumping a row that is, or was left by a crashed process, mid
  -accumulation, without guessing between the two from ``dirty`` and
  ``progress_cursor`` alone. See ``facet_summary.py``'s module docstring.

The sweep's whole query is "projects with a dirty row," backed by
``ix_ontology_prop_facet_summary_dirty`` (partial on ``dirty``, so a
caught-up project costs it nothing).

Adds no indexes on ``ontology_property_values`` itself (among the
largest tables, and an index-diet target; ``tenant_id`` is essentially
never null on a hosted deployment, so a partial
``WHERE tenant_id IS NULL`` index would sit empty there while
``CREATE INDEX CONCURRENTLY`` still pays for three full heap scans, and
deploys run ``alembic upgrade head`` synchronously). The chunk
scan's untenanted arm instead gets an ordered index scan on the existing
``ix_ontology_prop_values_{number,date,text}`` by spelling out the
index's full column prefix in its own ``ORDER BY`` -- see
``facet_summary._run_chunk``'s docstring.

Revision ID: 0627
Revises: 0626
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0627"
down_revision: Union[str, None] = "0626"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "ontology_property_facet_summary",
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("property_name", sa.String(length=128), nullable=False),
        sa.Column("value_type", sa.String(length=16), nullable=False),
        sa.Column("policy_scope", sa.String(length=16), nullable=False),
        # Published (complete-only) aggregate.
        sa.Column("count", sa.Integer(), nullable=False),
        sa.Column("min_number", sa.Numeric(), nullable=True),
        sa.Column("max_number", sa.Numeric(), nullable=True),
        sa.Column("min_date", sa.Date(), nullable=True),
        sa.Column("max_date", sa.Date(), nullable=True),
        sa.Column("top_values", postgresql.JSON(astext_type=sa.Text()), nullable=True),
        sa.Column(
            "computed_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("source_revision_id", sa.Uuid(), nullable=True),
        sa.Column("dirty", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("complete", sa.Boolean(), nullable=False, server_default=sa.false()),
        # In-flight chunked-scan state; published columns above are untouched
        # until the scan reaches the end of the property's range.
        sa.Column("progress_cursor", sa.Text(), nullable=True),
        sa.Column("staging_count", sa.Integer(), nullable=True),
        sa.Column("staging_min_number", sa.Numeric(), nullable=True),
        sa.Column("staging_max_number", sa.Numeric(), nullable=True),
        sa.Column("staging_min_date", sa.Date(), nullable=True),
        sa.Column("staging_max_date", sa.Date(), nullable=True),
        sa.Column("staging_top_values", postgresql.JSON(astext_type=sa.Text()), nullable=True),
        # Policy-carrier id-set fingerprint (public scope only).
        sa.Column("carrier_count", sa.Integer(), nullable=True),
        sa.Column("carrier_hash", sa.Numeric(), nullable=True),
        # Compare-and-set generation guarding an in-flight accumulation
        # from a dirty-mark landing mid-pass (see the module docstring).
        sa.Column("dirty_generation", sa.Integer(), nullable=False, server_default="0"),
        # Non-NULL while a pass is actively accumulating this row; lets a
        # dirty-mark skip an idle dirty row without taking its lock.
        sa.Column("accumulating_generation", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_ontology_prop_facet_summary_lookup",
        "ontology_property_facet_summary",
        ["project_id", "policy_scope", "property_name"],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )
    op.create_index(
        "ix_ontology_prop_facet_summary_project",
        "ontology_property_facet_summary",
        ["project_id"],
    )
    op.create_index(
        "ix_ontology_prop_facet_summary_dirty",
        "ontology_property_facet_summary",
        ["project_id"],
        postgresql_where=sa.text("dirty"),
    )


def downgrade() -> None:
    op.drop_table("ontology_property_facet_summary")


__all__ = ["downgrade", "upgrade"]
