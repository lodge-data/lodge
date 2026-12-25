"""Tenant row-level security: which tables are policed, and how.

Every table with a ``tenant_id`` column is policed by Postgres itself, so a
request running for a tenant cannot read or write another tenant's rows even
when a query forgets its tenant filter. The tenant comes from the
``lodge.tenant_id`` setting that ``backend.core.db.access_settings`` stamps on
every transaction from the ambient request or job context.

Visibility, by table kind:

* **Project tables** (have ``project_id``): a row is visible when its tenant is
  the caller's, or when it has no tenant and sits in one of the caller's
  projects or in a legacy project with no tenant. Rows written by a context
  with no tenant (a system administrator working in a tenant's project, a
  background job) carry no tenant yet belong to that project, and the
  application has always shown them there; project access likewise leaves
  projects with no tenant open to every tenant.
* **Strict tables** (no ``project_id``): the row's tenant must be the caller's.
* **Catalog tables**: rows with no tenant are shared defaults every tenant
  reads (built-in roles, system edge types, the LLM model catalog). Tenants
  write only their own rows, except where a table names deployment rows a
  tenant flow writes (the geocoding cache, the partition registry).
* **Exempt tables** are not policed; each one says why.

Two tiers, chosen per table from its indexes:

* **Reads and writes policed** (one ``FOR ALL`` policy) when every index on the
  table can be used with leakproof operators only.
* **Writes policed** when an index needs a non-leakproof operator (trigram
  search, the identity-resolution name expressions, JSON and array lookups,
  numeric ranges). Under any row-security policy Postgres refuses to let such
  an operator drive an index scan, which turned an index-only lookup into a
  full table scan in measurement. These tables refuse inserts and updates that
  carry another tenant and limit updates and deletes to the caller's rows;
  reads stay with the application's tenant filter, as before this stage.

A transaction with no tenant (system jobs, startup, system administrators,
single-tenant installs) sees every row, exactly as the application's own
tenant filter treats it today. This stage guarantees isolation whenever a
tenant is set; making tenantless access an explicit system scope is the next
stage.

The schema owner is not subject to these policies (Postgres exempts a table's
owner), so migrations, backups and owner maintenance are unaffected. Only the
runtime role is policed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Iterable

from sqlalchemy import text

POLICY_NAME = "lodge_tenant_isolation"
WRITE_READ_POLICY_NAME = "lodge_tenant_read_open"
WRITE_INSERT_POLICY_NAME = "lodge_tenant_insert"
WRITE_UPDATE_POLICY_NAME = "lodge_tenant_update"
WRITE_DELETE_POLICY_NAME = "lodge_tenant_delete"

#: The caller's tenant, or NULL when the transaction runs without one. The
#: NULLIF keeps an empty setting from being cast to uuid.
CALLER_TENANT_SQL = "NULLIF(current_setting('lodge.tenant_id', true), '')::uuid"
_NO_CALLER_TENANT_SQL = "COALESCE(current_setting('lodge.tenant_id', true), '') = ''"
# Policies read the setting through scalar subqueries, which Postgres evaluates
# once per statement (an InitPlan) instead of once per row, and which leave a
# plain ``tenant_id = <param>`` that an index on tenant_id can serve. Column
# defaults cannot hold subqueries, so they use CALLER_TENANT_SQL directly.
_CALLER_TENANT = f"(SELECT {CALLER_TENANT_SQL})"
_NO_CALLER_TENANT = f"(SELECT {_NO_CALLER_TENANT_SQL})"
#: Projects whose untenanted rows the caller sees: the caller's tenant's and
#: the legacy ones with no tenant.
_CALLER_PROJECTS_SQL = (
    f"SELECT owned.id FROM projects owned WHERE owned.tenant_id = {_CALLER_TENANT} "
    "OR owned.tenant_id IS NULL"
)
# Project tables match against ``ARRAY(...)``, an InitPlan built once per
# statement, never ``project_id IN (...)``. The planner turns ``IN`` into a
# hashed SubPlan and charges building its hash on every rescan of the policed
# scan (the executor builds it once), so a join's parameterized index probe
# looked as costly as one projects scan per outer row and lost to a merge or
# hash join over the whole table: the layered merge's batch updates on
# entity_identifier_claims and ontology_property_provenance did exactly that.
CALLER_PROJECT_MATCH_SQL = f"project_id = ANY (ARRAY({_CALLER_PROJECTS_SQL}))"

#: Hash-chained, append-only tables. ``tenant_id`` is part of each row's
#: hash, so no tenant walker may delete a row or rewrite its ``tenant_id``:
#: tenant purge keeps the rows and project tenant moves skip the table.
HASH_CHAINED_TABLES: dict[str, str] = {
    "audit_log": (
        "tenant_id is part of each row's hash, and every writer reads the global "
        "chain head across tenants to link the next row"
    ),
}

#: Not policed. Each entry names why.
EXEMPT_TABLES: dict[str, str] = {
    **HASH_CHAINED_TABLES,
    "usage_admissions": (
        "admission writes a deployment-wide row (no tenant) for every tenant "
        "operation and locks on it"
    ),
    "scheduled_task_state": "deployment-wide scheduler state keyed by task name",
    "system_settings": "deployment-wide settings read at startup",
    "backup_schedule_config": (
        "a tenant's schedule falls back to the global row (no tenant) when it has none of its own"
    ),
    "users": (
        "sign-in resolves accounts before a tenant is known, and system "
        "administrators (no tenant) appear in tenant projects; access is the "
        "next stage's project-membership policy"
    ),
    "user_email_identities": "resolved during sign-in, before a tenant is known",
    "growth_trials": (
        "one Growth trial per email is checked across every organization, and the "
        "record outlives its organization with no tenant; only billing code reads it"
    ),
    "tenant_backfill_ledger": (
        "the tenant backfill's revert ledger, written and read only by the schema owner"
    ),
}

#: Rows with no tenant are shared defaults every tenant may read.
CATALOG_TABLES: dict[str, str] = {
    "projects": (
        "a project with no tenant is open to every caller (project_access."
        "tenant_mismatch); tenant projects stay private to their tenant"
    ),
    "llm_models": "the built-in model catalog, seeded at startup",
    "asset_edge_type_definitions": "system edge types seeded by migrations",
    "identity_namespaces": "built-in identity namespaces seeded without a tenant",
    "role_definitions": "built-in roles shared by every tenant",
    "managed_provider_cache": "deployment-wide geocoding cache",
    "dynamic_partition_keys": (
        "a deployment-wide registry unique on (spec, key) with no tenant in the key"
    ),
    "broadcast_messages": (
        "a broadcast with no tenant is a deployment-wide notice every signed-in "
        "user sees; the routes scope the rest to the caller's tenant and project"
    ),
    "asset_custom_field_schemas": (
        "a schema with no tenant is a global field definition every tenant's "
        "projects merge in, read-only to tenants"
    ),
}

#: Catalog tables whose deployment rows (no tenant) tenant flows also write.
CATALOG_SHARED_WRITE_TABLES: frozenset[str] = frozenset(
    {"managed_provider_cache", "dynamic_partition_keys"}
)

#: Views over policed tables. A view runs with its owner's rights by default,
#: and the owner is exempt from row security, so these must run as the caller.
SECURITY_INVOKER_VIEWS: tuple[str, ...] = (
    "ontology_relationship_edges",
    "ontology_relationship_evidence",
    "ontology_relationship_evidence_compact",
)


@dataclass(frozen=True)
class TenantTable:
    name: str
    has_project_id: bool
    #: Indexes whose use would need a non-leakproof operator (see module docs).
    read_blockers: tuple[str, ...] = ()

    @property
    def kind(self) -> str:
        if self.name in EXEMPT_TABLES:
            return "exempt"
        if self.name in CATALOG_TABLES:
            return "catalog"
        return "project" if self.has_project_id else "strict"

    @property
    def reads_policed(self) -> bool:
        return not self.read_blockers


_TABLES_SQL = """
SELECT c.relname,
       EXISTS (
           SELECT 1 FROM pg_attribute p
           WHERE p.attrelid = c.oid AND p.attname = 'project_id' AND NOT p.attisdropped
       ) AS has_project_id
FROM pg_attribute a
JOIN pg_class c ON c.oid = a.attrelid
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p')
  AND NOT c.relispartition
  AND a.attname = 'tenant_id' AND NOT a.attisdropped
ORDER BY c.relname
"""

_INDEXES_SQL = """
SELECT t.relname AS table_name,
       i.relname AS index_name,
       am.amname,
       ix.indexprs IS NOT NULL AS has_expression,
       EXISTS (
           SELECT 1 FROM unnest(ix.indkey[0:ix.indnkeyatts - 1]) AS key(attnum)
           JOIN pg_attribute col ON col.attrelid = t.oid AND col.attnum = key.attnum
           WHERE format_type(col.atttypid, col.atttypmod) ~ '^(numeric|json|jsonb|tsvector)'
              OR format_type(col.atttypid, col.atttypmod) LIKE '%[]'
       ) AS has_risky_key_type,
       EXISTS (
           SELECT 1 FROM unnest(ix.indclass[0:ix.indnkeyatts - 1]) AS cls(oid)
           JOIN pg_opclass oc ON oc.oid = cls.oid
           WHERE oc.opcname ~ '(pattern_ops|trgm)'
       ) AS has_pattern_opclass,
       pg_get_expr(ix.indpred, ix.indrelid) AS predicate,
       ix.indnkeyatts < ix.indnatts AS is_covering,
       ARRAY(
           SELECT col.attname::text FROM unnest(ix.indkey) AS key(attnum)
           JOIN pg_attribute col ON col.attrelid = t.oid AND col.attnum = key.attnum
       ) AS column_names,
       EXISTS (
           SELECT 1 FROM pg_attribute col
           WHERE col.attrelid = t.oid AND col.attname = 'project_id' AND NOT col.attisdropped
       ) AS table_has_project_id
FROM pg_index ix
JOIN pg_class i ON i.oid = ix.indexrelid
JOIN pg_class t ON t.oid = ix.indrelid
JOIN pg_am am ON am.oid = i.relam
JOIN pg_namespace n ON n.oid = t.relnamespace
WHERE n.nspname = 'public'
"""

_PLAIN_IDENTIFIER = re.compile(r"[a-z_][a-z0-9_]*")

#: A partial-index predicate that calls a function or uses a JSON, array or
#: pattern operator. A query must prove such a predicate from its own
#: conditions, which row security forbids for non-leakproof ones.
_RISKY_PREDICATE = re.compile(r"->|\?|@>|<@|~~|\[|\b[a-z_][a-z0-9_]*\(", re.IGNORECASE)


def _blocks_reads(row: Any) -> bool:
    """Whether row security on this index's table would stop the index being used.

    Under a row-security policy Postgres evaluates the policy before any query
    condition whose operator is not leakproof, so such a condition can no
    longer drive an index scan. That holds whether or not the policy would
    pass, because the planner cannot know. ``lower``, ``regexp_replace``,
    ``LIKE``, JSON and array operators, full-text match and ``numeric``
    comparisons are all non-leakproof; uuid, text equality and ordering,
    integers and timestamps are leakproof. Measured on 200,000 entities, the
    identity-resolution blocking lookup went from an index-only scan in
    0.07 ms to a full scan in 106 ms.

    A covering index (one with ``INCLUDE`` columns) exists to answer queries
    from the index alone. The policy reads ``tenant_id`` and ``project_id``, so
    unless the index carries them every match goes back to the table, and the
    planner abandons the index for another one (the branch ledger's overlay
    and identity probes).
    """

    if row.amname not in {"btree", "hash"}:
        return True
    if row.has_expression or row.has_risky_key_type or row.has_pattern_opclass:
        return True
    if row.is_covering:
        policy_columns = {"tenant_id", "project_id"} if row.table_has_project_id else {"tenant_id"}
        if not policy_columns <= set(row.column_names):
            return True
    return bool(row.predicate) and bool(_RISKY_PREDICATE.search(row.predicate))


def tenant_tables(connection: Any) -> list[TenantTable]:
    """Every base table in ``public`` with a ``tenant_id`` column, classified."""

    blockers: dict[str, list[str]] = {}
    for row in connection.execute(text(_INDEXES_SQL)).all():
        if _blocks_reads(row):
            blockers.setdefault(row.table_name, []).append(row.index_name)
    tables = [
        TenantTable(
            name=row[0],
            has_project_id=bool(row[1]),
            read_blockers=tuple(sorted(blockers.get(row[0], ()))),
        )
        for row in connection.execute(text(_TABLES_SQL)).all()
    ]
    # Policy statements interpolate table names, so refuse any name that is
    # not a plain identifier rather than quoting around it.
    unexpected = sorted(
        table.name for table in tables if not _PLAIN_IDENTIFIER.fullmatch(table.name)
    )
    if unexpected:
        raise ValueError(f"tenant tables with names that are not plain identifiers: {unexpected}")
    return tables


def _visible_sql(table: TenantTable) -> str:
    own = f"{_NO_CALLER_TENANT} OR tenant_id = {_CALLER_TENANT}"
    if table.kind == "catalog":
        return f"({own} OR tenant_id IS NULL)"
    if table.kind == "project":
        # An untenanted row belongs to whoever may open its project: the
        # caller's tenant's projects, and legacy projects with no tenant,
        # which project access (``tenant_mismatch``) leaves open to everyone.
        return f"({own} OR (tenant_id IS NULL AND {CALLER_PROJECT_MATCH_SQL}))"
    return f"({own})"


def _writable_sql(table: TenantTable) -> str:
    if table.kind == "catalog" and table.name not in CATALOG_SHARED_WRITE_TABLES:
        return f"({_NO_CALLER_TENANT} OR tenant_id = {_CALLER_TENANT})"
    return _visible_sql(table)


#: Every policy name this module creates, for clean re-installs and removal.
ALL_POLICY_NAMES: tuple[str, ...] = (
    POLICY_NAME,
    WRITE_READ_POLICY_NAME,
    WRITE_INSERT_POLICY_NAME,
    WRITE_UPDATE_POLICY_NAME,
    WRITE_DELETE_POLICY_NAME,
)


def install_statements(table: TenantTable) -> list[str]:
    """Statements that police ``table``; re-running them is safe.

    A table whose indexes only need leakproof operators is policed for reads
    and writes with one policy. A table with an index row security would bar
    (``read_blockers``) is policed for writes only: inserts and updates must
    carry the caller's tenant and updates and deletes reach only the caller's
    rows, while reads stay with the application's tenant filter, so its hot
    read paths keep their indexes.

    Tables that are not catalogs also default ``tenant_id`` to the caller's
    tenant, so a Core or raw insert that omits the column is stamped the way
    the ORM insert hook stamps ORM rows. Catalog rows with no tenant are
    deliberate, so catalog tables keep no default.
    """

    if table.kind == "exempt":
        return []
    statements: list[str] = []
    if table.kind in {"project", "strict"}:
        statements.append(
            f"ALTER TABLE {table.name} ALTER COLUMN tenant_id SET DEFAULT {CALLER_TENANT_SQL}"
        )
    statements.append(f"ALTER TABLE {table.name} ENABLE ROW LEVEL SECURITY")
    statements += [f"DROP POLICY IF EXISTS {name} ON {table.name}" for name in ALL_POLICY_NAMES]
    visible, writable = _visible_sql(table), _writable_sql(table)
    if table.reads_policed:
        statements.append(
            f"CREATE POLICY {POLICY_NAME} ON {table.name} AS PERMISSIVE FOR ALL "
            f"USING {visible} WITH CHECK {writable}"
        )
    else:
        statements += [
            f"CREATE POLICY {WRITE_READ_POLICY_NAME} ON {table.name} FOR SELECT USING (true)",
            f"CREATE POLICY {WRITE_INSERT_POLICY_NAME} ON {table.name} FOR INSERT "
            f"WITH CHECK {writable}",
            f"CREATE POLICY {WRITE_UPDATE_POLICY_NAME} ON {table.name} FOR UPDATE "
            f"USING {visible} WITH CHECK {writable}",
            f"CREATE POLICY {WRITE_DELETE_POLICY_NAME} ON {table.name} FOR DELETE USING {visible}",
        ]
    return statements


def uninstall_statements(table: TenantTable) -> list[str]:
    if table.kind == "exempt":
        return []
    statements = [f"DROP POLICY IF EXISTS {name} ON {table.name}" for name in ALL_POLICY_NAMES]
    statements.append(f"ALTER TABLE {table.name} DISABLE ROW LEVEL SECURITY")
    if table.kind in {"project", "strict"}:
        statements.append(f"ALTER TABLE {table.name} ALTER COLUMN tenant_id DROP DEFAULT")
    return statements


def view_statements(*, security_invoker: bool) -> list[str]:
    value = "true" if security_invoker else "false"
    return [
        f"ALTER VIEW IF EXISTS {view} SET (security_invoker = {value})"
        for view in SECURITY_INVOKER_VIEWS
    ]


def policed(tables: Iterable[TenantTable]) -> list[TenantTable]:
    return [table for table in tables if table.kind != "exempt"]


__all__ = [
    "ALL_POLICY_NAMES",
    "CALLER_PROJECT_MATCH_SQL",
    "CALLER_TENANT_SQL",
    "CATALOG_SHARED_WRITE_TABLES",
    "CATALOG_TABLES",
    "EXEMPT_TABLES",
    "HASH_CHAINED_TABLES",
    "POLICY_NAME",
    "WRITE_DELETE_POLICY_NAME",
    "WRITE_INSERT_POLICY_NAME",
    "WRITE_READ_POLICY_NAME",
    "WRITE_UPDATE_POLICY_NAME",
    "SECURITY_INVOKER_VIEWS",
    "TenantTable",
    "install_statements",
    "policed",
    "tenant_tables",
    "uninstall_statements",
    "view_statements",
]
