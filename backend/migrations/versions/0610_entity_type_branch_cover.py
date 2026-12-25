"""Cover entity-type counts per Main arm; drop the index they replace.

After a layered merge, Main reads entities in two arms: base rows
(``project_branch_id IS NULL``) and merged members' rows
(``project_branch_id IN`` the members). The entity-type facet counts and dates
rows per type (``count(*)``, ``max(coalesce(valid_from, updated_at))``) and the
workspace kind counts count them. No index held ``valid_from``, ``updated_at``
or ``tenant_id`` next to the branch label, so both read the heap, which is slow on a
large project.

``ix_entities_active_branch_type`` keys ``(project_id, project_branch_id,
entity_type)`` so each arm reads only its own rows, in type order, and
INCLUDEs every column those reads touch, so both arms are index-only.

It replaces ``ix_entities_project_tenant_active_type``: its
``(project_id, tenant_id, entity_type)`` prefix is also the prefix of
``ix_entities_project_tenant_source_scope`` (same predicate), so the count of
indexes every entity write maintains stays the same.

Built CONCURRENTLY with the long build wait (``entities`` is large and
materialization transactions can run for minutes), then the old index is dropped
with short, retried waits.

Revision ID: 0610
Revises: 0609
"""

import sqlalchemy as sa
from alembic import op

from backend.migrations.concurrent_indexes import (
    LONG_BUILD_LOCK_TIMEOUT_MS,
    drop_index_concurrently,
    ensure_index_concurrently,
)

revision = "0610"
down_revision = "0609"
branch_labels = None
depends_on = None

_INDEX = "ix_entities_active_branch_type"
_REPLACED = "ix_entities_project_tenant_active_type"
_ACTIVE = "archived_at IS NULL"
#: About four minutes of 5 s attempts: long enough to find a gap between
#: materialization transactions.
_DROP_ATTEMPTS = 24


def upgrade() -> None:
    ensure_index_concurrently(
        op,
        index_name=_INDEX,
        build_lock_timeout_ms=LONG_BUILD_LOCK_TIMEOUT_MS,
        table_name="entities",
        columns=["project_id", "project_branch_id", "entity_type"],
        include=["tenant_id", "valid_from", "updated_at", "id"],
        where=sa.text(_ACTIVE),
        expected_fragments=(
            "using btree (project_id, project_branch_id, entity_type)",
            "include (tenant_id, valid_from, updated_at, id)",
            "where (archived_at is null)",
        ),
    )
    drop_index_concurrently(op, _REPLACED, attempts=_DROP_ATTEMPTS)


def downgrade() -> None:
    ensure_index_concurrently(
        op,
        index_name=_REPLACED,
        build_lock_timeout_ms=LONG_BUILD_LOCK_TIMEOUT_MS,
        table_name="entities",
        columns=["project_id", "tenant_id", "entity_type"],
        where=sa.text(_ACTIVE),
        expected_fragments=(
            "using btree (project_id, tenant_id, entity_type)",
            "where (archived_at is null)",
        ),
    )
    drop_index_concurrently(op, _INDEX, attempts=_DROP_ATTEMPTS)
