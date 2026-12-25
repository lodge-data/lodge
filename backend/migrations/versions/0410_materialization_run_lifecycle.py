"""Materialization runs adopt the shared run lifecycle.

The table already had a lease. What it did not have was a way to tell a
working run from a wedged one: ``lease_expires_at`` says a process is alive,
and a process blocked inside one unbounded read is alive for as
long as it reports no rows done. This adds the second clock
(``progress_at``), an absolute ceiling (``deadline_at``), a run age that
survives reclaim (``first_claimed_at``), an attempt cap, run-level monotonic
units, and the two reason columns that make "not running" legible.

The ``stalled`` status literal is added at the same time, which is why both
partial indexes are rebuilt here. Leaving ``stalled`` out of
``uq_tabular_ontology_runs_active_mapping`` would let a stalled run stop
blocking enqueue, and two concurrent materializations of one mapping is a
worse failure than the one this migration exists to fix.

This schema step grants in-flight rows one grace window: ``progress_at`` starts
at now, ``deadline_at`` initially stays NULL, and ``first_claimed_at`` inherits
``started_at`` so run age is not lost. Revision 0413 completes the staged
rollout by assigning finite deadlines to legacy active rows.

Revision ID: 0410
Revises: 0409
"""

from __future__ import annotations

import importlib

import sqlalchemy as sa
from alembic import op

from backend.migrations.concurrent_indexes import (
    drop_index_concurrently,
    replace_index_concurrently,
)

revision = "0410"
down_revision = "0409"
branch_labels = None
depends_on = None

_TABLE = "tabular_ontology_materialization_runs"
_ACTIVE_INDEX = "uq_tabular_ontology_runs_active_mapping"
_LEASE_INDEX = "ix_tabular_ontology_materialization_runs_run_lease_active"
_OLD_LEASE_INDEX = "ix_tabular_mat_runs_lease_expiry"
_LEASE_REPLACEMENT = "ix_tabular_mat_runs_lease_active_0410"
_ACTIVE_REPLACEMENT = "uq_tabular_ontology_runs_active_mapping_0410"

_OLD_ACTIVE = "status IN ('queued', 'running')"
_NEW_ACTIVE = "status IN ('queued', 'running', 'stalled')"


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    # The old tree contained two different migrations with each of revision
    # ids 0405-0407. Alembic could therefore reach 0409 with either the geo
    # schema or the lifecycle schema applied. Reconcile the missing half from
    # actual schema state; alembic_version cannot tell us which half won.
    if "entity_geo_positions" not in set(inspector.get_table_names()):
        for module_name in (
            "backend.migrations.versions.0405_entity_geo_placement",
            "backend.migrations.versions.0406_geo_projection_space",
            "backend.migrations.versions.0407_geo_read_path_indexes",
        ):
            importlib.import_module(module_name).upgrade()
        inspector = sa.inspect(bind)

    existing = {column["name"] for column in inspector.get_columns(_TABLE)}
    lifecycle_was_missing = "heartbeat_at" not in existing
    additions = (
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("progress_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deadline_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("first_claimed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("work_units_done", sa.BigInteger(), nullable=False, server_default=sa.text("0")),
        sa.Column("work_units_total", sa.BigInteger(), nullable=True),
        sa.Column("failure_kind", sa.String(length=32), nullable=True),
        sa.Column("blocked_reason", sa.String(length=200), nullable=True),
    )
    for column in additions:
        if column.name not in existing:
            op.add_column(_TABLE, column)

    # In-flight rows get one full stall window before anything can flag them,
    # so a deploy does not turn every running materialization stalled at once.
    if lifecycle_was_missing:
        op.execute(
            sa.text(
                f"""
            UPDATE {_TABLE}
            SET
                first_claimed_at = started_at,
                progress_at = now(),
                heartbeat_at = COALESCE(heartbeat_at, now()),
                work_units_done = GREATEST(rows_processed, 0),
                work_units_total = NULLIF(rows_total, 0)
            WHERE {_OLD_ACTIVE}
                """
            )
        )

    # Build replacements before dropping the old indexes. In particular, the
    # unique active-run index must never have a gap where duplicate work can
    # enqueue. These checks run even when the columns already exist so a retry
    # repairs an invalid index left by an interrupted concurrent build.
    replace_index_concurrently(
        op,
        index_name=_LEASE_INDEX,
        replacement_name=_LEASE_REPLACEMENT,
        table_name=_TABLE,
        columns=["lease_expires_at"],
        expected_fragments=("lease_expires_at", "stalled"),
        where=sa.text(_NEW_ACTIVE),
    )
    replace_index_concurrently(
        op,
        index_name=_ACTIVE_INDEX,
        replacement_name=_ACTIVE_REPLACEMENT,
        table_name=_TABLE,
        columns=["mapping_id", "project_branch_id"],
        expected_fragments=("unique index", "mapping_id", "project_branch_id", "stalled"),
        unique=True,
        nulls_not_distinct=True,
        where=sa.text(_NEW_ACTIVE),
    )
    drop_index_concurrently(op, _OLD_LEASE_INDEX)


def downgrade() -> None:
    # Nothing can be left at 'stalled' with the literal gone from every
    # predicate: it would be invisible to enqueue and to recovery alike.
    op.execute(sa.text(f"UPDATE {_TABLE} SET status = 'running' WHERE status = 'stalled'"))

    replace_index_concurrently(
        op,
        index_name=_ACTIVE_INDEX,
        replacement_name=_ACTIVE_REPLACEMENT,
        table_name=_TABLE,
        columns=["mapping_id", "project_branch_id"],
        expected_fragments=("unique index", "mapping_id", "project_branch_id", "queued", "running"),
        unexpected_fragments=("stalled",),
        unique=True,
        nulls_not_distinct=True,
        where=sa.text(_OLD_ACTIVE),
    )

    replace_index_concurrently(
        op,
        index_name=_OLD_LEASE_INDEX,
        replacement_name=_LEASE_REPLACEMENT,
        table_name=_TABLE,
        columns=["lease_expires_at"],
        expected_fragments=("lease_expires_at", "is not null"),
        where=sa.text("lease_expires_at IS NOT NULL"),
    )
    drop_index_concurrently(op, _LEASE_INDEX)

    for column in (
        "blocked_reason",
        "failure_kind",
        "work_units_total",
        "work_units_done",
        "attempt_count",
        "first_claimed_at",
        "deadline_at",
        "progress_at",
        "heartbeat_at",
    ):
        op.drop_column(_TABLE, column)
