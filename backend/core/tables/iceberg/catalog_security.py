"""Tenant row-level security on PyIceberg's catalog tables.

The catalog's two bookkeeping tables live outside ``public``, so the tenant
policies installed for application tables (``backend.core.db.tenant_policies``)
never reach them. Each row names a namespace, and a table's namespace carries
its tenant (``t_<tenant hex>__p_<project hex>``, see ``identity``), so the policy
reads the tenant from that prefix and compares it with the ``lodge.tenant_id``
setting that ``backend.core.db.access_settings`` stamps on every transaction,
the catalog engine's included.

Visibility matches the application tables: a transaction with no tenant sees
every row; a tenant sees its own namespaces and the untenanted ``p_`` namespaces
of legacy projects with no tenant. A tenant can neither read another tenant's
metadata pointer nor write one into another tenant's namespace.

The catalog bootstrap installs this as the schema owner, right after PyIceberg
creates the tables, so a separate catalog database gets the same policy. Each
statement runs only when its effect is missing: ``CREATE POLICY`` and ``ALTER
TABLE`` take an ACCESS EXCLUSIVE lock, which no process start should queue for.
"""

from __future__ import annotations

import uuid

from sqlalchemy import text
from sqlalchemy.engine import Connection

from backend.core.db.tenant_policies import CALLER_TENANT_SQL, POLICY_NAME
from backend.core.security.sql_safety import quote_ident
from backend.core.tables.iceberg.identity import tenant_namespace_prefix

#: PyIceberg's catalog tables and the column holding each row's namespace.
_CATALOG_NAMESPACE_COLUMNS = {
    "iceberg_tables": "table_namespace",
    "iceberg_namespace_properties": "namespace",
}
_TENANT_PREFIX_LENGTH = len(tenant_namespace_prefix(uuid.UUID(int=0)))


def _namespace_visible_sql(column: str) -> str:
    """Whether the caller's transaction may see a row in namespace ``column``.

    The caller's values are scalar subqueries, evaluated once per statement.
    """

    namespace = quote_ident(column)
    caller_prefix = f"(SELECT 't_' || replace(({CALLER_TENANT_SQL})::text, '-', '') || '__')"
    return (
        f"(SELECT {CALLER_TENANT_SQL}) IS NULL "
        f"OR left({namespace}, 2) <> 't_' "
        f"OR left({namespace}, {_TENANT_PREFIX_LENGTH}) = {caller_prefix}"
    )


def install_catalog_row_security(connection: Connection, schema: str) -> None:
    """Enable row security and the tenant policy on each catalog table present."""

    # Processes starting together would otherwise race to create the policy.
    connection.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:key))"),
        {"key": f"lodge.iceberg_catalog_row_security.{schema}"},
    )
    for table, column in _CATALOG_NAMESPACE_COLUMNS.items():
        state = connection.execute(
            text(
                "SELECT c.relrowsecurity, EXISTS (SELECT 1 FROM pg_policy p "
                "WHERE p.polrelid = c.oid AND p.polname = :policy) "
                "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE n.nspname = :schema AND c.relname = :table AND c.relkind = 'r'"
            ),
            {"schema": schema, "table": table, "policy": POLICY_NAME},
        ).first()
        if state is None:
            continue
        enabled, has_policy = state
        qualified = f"{quote_ident(schema)}.{quote_ident(table)}"
        if not has_policy:
            visible = _namespace_visible_sql(column)
            connection.execute(
                text(
                    f"CREATE POLICY {quote_ident(POLICY_NAME)} ON {qualified} FOR ALL "
                    f"USING ({visible}) WITH CHECK ({visible})"
                )
            )
        if not enabled:
            connection.execute(text(f"ALTER TABLE {qualified} ENABLE ROW LEVEL SECURITY"))


__all__ = ["install_catalog_row_security"]
