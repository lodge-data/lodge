"""Version the inputs of a cached relationship read.

A read that returns relationships (``POST /ontology/relationships/traverse``)
depends on tables the entity reads of revision 0644 do not: the physical
relationship rows, the bundles and mappings that carry tabular relationships, and
the contribution and projection rows whose existence makes a bundle visible. The
same statement-level triggers append the project's ``read_cache_changes`` row when
any of them changes, so a stored traversal can never outlive a write it did not see.

The candidate read admitted ``review_status IN ('accepted', 'manual_asserted')``, which the
partial ``*_accepted`` endpoint indexes cannot serve, so an incoming walk fell back to
``ix_entity_relationships_to_entity_id`` and read every edge of a hub entity, wanted
or not. The read is now one arm per review state:
the accepted arm uses the existing ``*_accepted`` covering indexes (an
index-only read), and the
manual-asserted arm uses the two partial indexes added here, which hold only manually
asserted edges, so they cost almost nothing to store or
maintain on a table of millions of edges.

No index is added for the relationship policy probe: a JSON expression index on
``entity_relationships`` would make tenant row security bar its reads, so the cache
memoizes that probe per data version instead.

Revision ID: 0646
Revises: 0645
"""

from alembic import op

from backend.migrations.lock_retry import execute_with_lock_retries, trigger_steps
from backend.migrations.read_version_triggers import (
    RELATIONSHIP_VERSIONED_TABLES,
    TRUNCATE_FUNCTION,
    drop_statements,
    install_statements,
)

revision = "0646"
down_revision = "0645"
branch_labels = None
depends_on = None


def _install() -> list[str]:
    return install_statements(tables=RELATIONSHIP_VERSIONED_TABLES, pointers=())


_MANUAL_INDEXES = (
    ("ix_entity_relationships_project_tenant_type_from_manual", "from_entity_id"),
    ("ix_entity_relationships_project_tenant_type_to_manual", "to_entity_id"),
)


def upgrade() -> None:
    execute_with_lock_retries(op, trigger_steps(_install()))
    with op.get_context().autocommit_block():
        for name, endpoint in _MANUAL_INDEXES:
            op.execute(
                f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {name} "
                f"ON entity_relationships (project_id, tenant_id, relationship_type, {endpoint}) "
                "WHERE review_status = 'manual_asserted'"
            )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        for name, _ in _MANUAL_INDEXES:
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {name}")
    # The truncate function belongs to the entity family (0644); only the
    # relationship tables' own functions and triggers go.
    statements = [
        statement
        for statement in drop_statements(tables=RELATIONSHIP_VERSIONED_TABLES, pointers=())
        if statement != f"DROP FUNCTION IF EXISTS {TRUNCATE_FUNCTION}()"
    ]
    execute_with_lock_retries(op, trigger_steps(statements))
