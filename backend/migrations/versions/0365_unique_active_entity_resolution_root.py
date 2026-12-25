"""Prevent concurrent active root resolution runs for one contract.

Revision ID: 0365
Revises: 0364
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0365"
down_revision = "0364"
branch_labels = None
depends_on = None

_INDEX_NAME = "uq_entity_resolution_runs_one_active_root_per_contract"
_ACTIVE_ROOT_PREDICATE = sa.text(
    "status IN ('queued', 'running', 'cancelling') "
    "AND engine <> 'graph_repair' "
    "AND (metadata_json #>> '{resolution_cycle,cycle_run_id}') IS NULL"
)


def upgrade() -> None:
    _assert_no_duplicate_active_roots()
    op.create_index(
        _INDEX_NAME,
        "entity_resolution_runs",
        ["project_id", "contract_id"],
        unique=True,
        postgresql_where=_ACTIVE_ROOT_PREDICATE,
    )


def downgrade() -> None:
    op.drop_index(_INDEX_NAME, table_name="entity_resolution_runs")


def _assert_no_duplicate_active_roots() -> None:
    duplicates = (
        op.get_bind()
        .execute(
            sa.text(
                """
                SELECT
                    project_id,
                    contract_id,
                    count(*)::bigint AS active_rows,
                    array_agg(id ORDER BY created_at)::text[] AS active_run_ids
                FROM entity_resolution_runs
                WHERE status IN ('queued', 'running', 'cancelling')
                  AND engine <> 'graph_repair'
                  AND (metadata_json #>> '{resolution_cycle,cycle_run_id}') IS NULL
                GROUP BY project_id, contract_id
                HAVING count(*) > 1
                ORDER BY active_rows DESC, project_id ASC, contract_id ASC
                LIMIT 10
                """
            )
        )
        .mappings()
        .all()
    )
    if not duplicates:
        return
    details = ", ".join(
        f"project_id={row['project_id']} contract_id={row['contract_id']} "
        f"active_rows={row['active_rows']} active_run_ids={row['active_run_ids']}"
        for row in duplicates
    )
    raise RuntimeError(f"Cannot create {_INDEX_NAME} while duplicates exist: {details}")
