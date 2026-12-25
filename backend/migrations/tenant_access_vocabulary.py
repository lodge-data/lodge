"""Tenant access vocabulary, additive half (revision 0828).

Production serves the new release before an activation revision runs, and the
previous release keeps running until every container converges. This revision
therefore only adds things the previous release cannot notice:

* helper functions and a table of project name bindings
  (``access_dimension_names``), backfilled from the current keys;
* a trigger that binds each dimension the previous release inserts;
* unique indexes that nothing violates yet (tenant-wide tuple fingerprints,
  authorities per project) and the grant indexes the tenant-wide checks use.

No existing function, constraint or key changes. The new release resolves every
dimension through the bindings, which hold plain keys now and qualified keys
after the activation revision (``tenant_access_activation``).

``PHASE`` lets a profiler observe each phase boundary.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterator
from contextlib import contextmanager, nullcontext
from pathlib import Path
from typing import cast

import sqlalchemy as sa
from alembic import op
from alembic.operations import Operations

from backend.core.db.tenant_policies import install_statements, tenant_tables
from backend.migrations.concurrent_indexes import (
    LONG_BUILD_LOCK_TIMEOUT_MS,
    drop_index_concurrently,
    ensure_index_concurrently,
)
from backend.migrations.lock_retry import execute_with_lock_retries

logger = logging.getLogger(__name__)

SQL = Path(__file__).parent / "sql"
_PREPARE_SQL = SQL / "0828_prepare_access_vocabulary.sql"
PREFIX = "[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/"

#: Called with a phase name around each phase; the default observes nothing.
PHASE: Callable[[str], object] = lambda name: nullcontext()  # noqa: E731

TENANT_FINGERPRINT = "access_tuples_tenant_id_fingerprint_key"
TENANTLESS_FINGERPRINT = "ux_access_tuples_tenantless_fingerprint"
AUTHORITY_NEW = "access_key_authorities_project_dimension_key_holder_key"
TUPLE_MARKINGS = "ix_access_tuples_markings"
TUPLE_SCOPES = "ix_access_tuples_scope_requirements"
# One scope per tenant, or per project when it has no tenant, so the same index
# serves both. Each entry: name, columns, the text its definition must contain, filter.
_SCOPE = "(coalesce(tenant_id, project_id))"
_GRANT_INDEXES = (
    (
        "ix_access_principal_grants_scope_principal",
        [_SCOPE, "principal_kind", "principal_id", "key_id"],
        None,
    ),
    (
        "ix_access_principal_grants_scope_key",
        [_SCOPE, "key_id", "principal_kind", "principal_id"],
        None,
    ),
    (
        "ix_access_principal_grants_scope_dimension",
        [_SCOPE, "principal_kind", "principal_id", "dimension_id"],
        "dimension_id IS NOT NULL",
    ),
)

# Their new indexes need operators row security would bar, so the contract polices
# these tables for writes only. Every read already needs an admin receipt (the
# restrictive ``lodge_access_private`` policy), and the visibility refresh runs
# inside definer functions, so no read loses a tenant check it relied on.
_INDEXED_TABLES = ("access_tuples", "access_principal_grants")

_ADDED = (
    "public.lodge_access_tenant_visible(uuid)",
    "public.lodge_access_scope(uuid)",
    "public.lodge_access_in_scope(uuid,uuid,uuid)",
    "public.lodge_access_qualify(uuid,text)",
    "public.lodge_access_local_key(text)",
    "public.lodge_access_dimension_id(uuid,text)",
    "public.lodge_access_dimension_in_project(uuid,uuid)",
    "public.lodge_access_key_in_project(uuid,uuid)",
    "public.lodge_access_dimension_bind()",
)


@contextmanager
def phase(name: str) -> Iterator[None]:
    logger.info("tenant access vocabulary: %s", name)
    observed = PHASE(name)
    with observed if hasattr(observed, "__enter__") else nullcontext():  # type: ignore[attr-defined]
        yield


def operations() -> Operations:
    return cast(Operations, op)


def scalar(sql: str, **params: object) -> object:
    return op.get_bind().execute(sa.text(sql), params).scalar()


def steps(*statements: str) -> None:
    execute_with_lock_retries(operations(), statements)


def sql_steps(path: Path) -> list[str]:
    """The file's steps: each is idempotent and short, so it commits on its own.

    A step that cannot take its lock within the migration's lock timeout is retried
    until the writers holding it finish, and no lock outlives its step.
    """
    parts = (step.strip() for step in path.read_text().split("-- @step\n"))
    return [
        part
        for part in parts
        if any(line.strip() and not line.lstrip().startswith("--") for line in part.splitlines())
    ]


def run_sql(path: Path) -> None:
    steps(*sql_steps(path))


def upgrade() -> None:
    with phase("preflight"):
        duplicate = scalar(
            "SELECT 1 FROM public.access_tuples WHERE tenant_id IS NOT NULL "
            "GROUP BY tenant_id, fingerprint HAVING count(*) > 1 LIMIT 1"
        )
        if duplicate:
            raise RuntimeError("two projects of one tenant hold the same tuple fingerprint")
        clash = (
            op.get_bind()
            .execute(
                sa.text(
                    "SELECT project_id, regexp_replace(key, :prefix, '') "
                    "FROM public.access_dimensions "
                    "GROUP BY 1, 2 HAVING count(*) > 1 LIMIT 1"
                ),
                {"prefix": "^" + PREFIX},
            )
            .first()
        )
        if clash:
            raise RuntimeError(
                f"project {clash[0]} has two dimensions that differ only by a project prefix "
                f"on the key {clash[1]!r}; rename one before this revision can bind names"
            )
    with phase("objects"):
        run_sql(_PREPARE_SQL)
    with phase("names"):
        op.execute(
            "INSERT INTO public.access_dimension_names(tenant_id, project_id, name, dimension_id) "
            "SELECT tenant_id, project_id, public.lodge_access_local_key(key), id "
            "FROM public.access_dimensions ON CONFLICT DO NOTHING"
        )
        # Rows bound by the trigger while this ran are skipped above. Every dimension
        # must end up bound to its own project under its own name, or fail here.
        unbound = scalar(
            "SELECT count(*) FROM public.access_dimensions d WHERE NOT EXISTS ("
            "SELECT 1 FROM public.access_dimension_names n WHERE n.dimension_id = d.id "
            "AND n.project_id = d.project_id AND n.name = public.lodge_access_local_key(d.key))"
        )
        if unbound:
            raise RuntimeError(f"{unbound} dimensions could not be bound to a project name")
    with phase("indexes"):
        ensure_index_concurrently(
            operations(),
            index_name=TENANT_FINGERPRINT,
            table_name="access_tuples",
            columns=["tenant_id", "fingerprint"],
            expected_fragments=("tenant_id", "fingerprint"),
            unique=True,
            build_lock_timeout_ms=LONG_BUILD_LOCK_TIMEOUT_MS,
        )
        ensure_index_concurrently(
            operations(),
            index_name=TENANTLESS_FINGERPRINT,
            table_name="access_tuples",
            columns=["project_id", "fingerprint"],
            expected_fragments=("project_id", "fingerprint", "tenant_id is null"),
            unique=True,
            where=sa.text("tenant_id IS NULL"),
            build_lock_timeout_ms=LONG_BUILD_LOCK_TIMEOUT_MS,
        )
        for name, column, using in (
            (TUPLE_MARKINGS, "markings", "gin"),
            (TUPLE_SCOPES, "scope_requirements jsonb_path_ops", "gin"),
        ):
            ensure_index_concurrently(
                operations(),
                index_name=name,
                table_name="access_tuples",
                columns=[sa.text(column)],
                expected_fragments=("gin", column.split()[0]),
                using=using,
                build_lock_timeout_ms=LONG_BUILD_LOCK_TIMEOUT_MS,
            )
        ensure_index_concurrently(
            operations(),
            index_name=AUTHORITY_NEW,
            table_name="access_key_authorities",
            columns=["project_id", "dimension_id", "key_id", "holder_kind", "holder_id"],
            expected_fragments=("project_id", "dimension_id", "key_id", "holder_kind"),
            unique=True,
            nulls_not_distinct=True,
            build_lock_timeout_ms=LONG_BUILD_LOCK_TIMEOUT_MS,
        )
    with phase("grant_index"):
        for name, columns, where in _GRANT_INDEXES:
            ensure_index_concurrently(
                operations(),
                index_name=name,
                table_name="access_principal_grants",
                columns=[sa.text(column) if column == _SCOPE else column for column in columns],
                expected_fragments=("coalesce", *columns[1:]),
                where=sa.text(where) if where else None,
                build_lock_timeout_ms=LONG_BUILD_LOCK_TIMEOUT_MS,
            )
    with phase("policy"):
        steps(*_policy_statements())


def _policy_statements() -> list[str]:
    """Police the indexed tables the way their indexes at this moment allow."""
    return [
        statement
        for table in tenant_tables(op.get_bind())
        if table.name in _INDEXED_TABLES
        for statement in install_statements(table)
    ]


def downgrade() -> None:
    with phase("downgrade_indexes"):
        for name in (
            TENANT_FINGERPRINT,
            TENANTLESS_FINGERPRINT,
            AUTHORITY_NEW,
            TUPLE_MARKINGS,
            TUPLE_SCOPES,
        ):
            drop_index_concurrently(operations(), name)
        for name, _columns, _where in _GRANT_INDEXES:
            drop_index_concurrently(operations(), name)
    with phase("downgrade_policy"):
        steps(*_policy_statements())
    with phase("downgrade_objects"):
        steps(
            "DROP TRIGGER IF EXISTS lodge_access_dimension_bind ON public.access_dimensions",
            "DROP TABLE IF EXISTS public.access_dimension_names",
            "ALTER TABLE public.access_dimensions DROP COLUMN IF EXISTS qualified",
            *(f"DROP FUNCTION IF EXISTS {signature}" for signature in _ADDED),
        )
