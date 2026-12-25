"""Let the network source digest read its counts from indexes alone.

``lodge_network_graph_source_digest`` counts each source table's rows for a
project and takes their latest ``updated_at``, filtered to the rows Main (or
the selected branch) owns. Each table already has a freshness index keyed on
the project, tenant and ``updated_at``, but none carried ``project_branch_id``,
the column the branch filter reads, so the planner fetched every row from the
heap or scanned the table. On a large project that takes tens of seconds for each of
``entity_relationships``, ``ontology_relationship_contributions``,
``entity_identifier_claims`` and the compact assertion count, which also reads
the ``entity_tabular_contributions`` heap for the ``id`` its cover index
lacked. The digest runs before every rebuild and freshness
check, so these scans held up every map build.

Each index is rebuilt with the missing column added (built online, the old one
dropped, the new one renamed into its place), so the table keeps the same
number of indexes and every existing reader keeps the keys it uses. Builds use
the long timeouts the large tables need, and each drop retries its short lock
wait so a long materialization transaction does not fail the migration.

Revision ID: 0863_digest_freshness_covers
Revises: 0862_graph_record_restrictions
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

from backend.migrations.concurrent_indexes import (
    LONG_BUILD_LOCK_TIMEOUT_MS,
    LONG_BUILD_STATEMENT_TIMEOUT_MS,
    replace_index_concurrently,
)

revision = "0863_digest_freshness_covers"
down_revision = "0862_graph_record_restrictions"
branch_labels = None
depends_on = None

_DROP_ATTEMPTS = 12


# (index, table, key columns, INCLUDE before 0863, INCLUDE added, predicate).
# Plain tuples: Alembic loads this file without registering it as a module,
# which a dataclass needs.
_Cover = tuple[str, str, tuple[str, ...], tuple[str, ...], tuple[str, ...], str | None]

_COVERS: tuple[_Cover, ...] = (
    (
        "ix_entity_relationships_project_tenant_updated",
        "entity_relationships",
        ("project_id", "tenant_id", "updated_at"),
        (),
        ("project_branch_id",),
        None,
    ),
    (
        "ix_eic_graph_signature_freshness",
        "entity_identifier_claims",
        ("project_id", "tenant_id", "updated_at"),
        (),
        ("project_branch_id",),
        "revoked_at IS NULL",
    ),
    (
        "ix_orc_graph_signature_freshness",
        "ontology_relationship_contributions",
        ("project_id", "tenant_id", "updated_at"),
        (),
        ("project_branch_id",),
        None,
    ),
    (
        "ix_entity_tabular_contrib_project_tenant_audit_cover",
        "entity_tabular_contributions",
        ("project_id", "tenant_id"),
        ("entity_id", "relationship_id", "error", "project_branch_id", "updated_at"),
        ("id",),
        None,
    ),
    (
        "ix_entity_resolution_decision_recency",
        "entity_resolution_decisions",
        ("tenant_id", "project_id", "updated_at", "id"),
        (),
        ("project_branch_id",),
        None,
    ),
)


def _replace(*, expanded: bool) -> None:
    for name, table, columns, previous, added, where in _COVERS:
        include = [*previous, *added] if expanded else list(previous)
        fragments = [f".{table} using btree ({', '.join(columns)})"]
        excluded = ["unique index"]
        if include:
            fragments.append(f"include ({', '.join(include)})")
        else:
            excluded.append(" include ")
        if where is None:
            excluded.append(" where ")
        else:
            fragments.append(f"where ({where.lower()})")
        replace_index_concurrently(
            op,
            index_name=name,
            replacement_name=name[:55] + "_v0863",
            table_name=table,
            columns=list(columns),
            include=include or None,
            where=sa.text(where) if where is not None else None,
            expected_fragments=tuple(fragments),
            unexpected_fragments=tuple(excluded),
            build_lock_timeout_ms=LONG_BUILD_LOCK_TIMEOUT_MS,
            build_statement_timeout_ms=LONG_BUILD_STATEMENT_TIMEOUT_MS,
            drop_attempts=_DROP_ATTEMPTS,
        )


def upgrade() -> None:
    _replace(expanded=True)


def downgrade() -> None:
    _replace(expanded=False)
