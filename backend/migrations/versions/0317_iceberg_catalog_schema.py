"""Provision the dedicated Postgres schema for PyIceberg's SqlCatalog.

The Iceberg DataTable storage engine keeps its catalog bookkeeping tables
(``iceberg_tables``, ``iceberg_namespace_properties``) in a dedicated schema
so Alembic autogenerate — which only reflects the default ``public`` schema —
never emits a spurious drop for them, and so they're visually separated from
the SQLModel-managed application tables. PyIceberg creates those tables inside
this schema on first use via the connection ``search_path``; this migration
just guarantees the schema exists as part of the deploy. The catalog also
self-bootstraps the schema defensively (fresh / test databases without a full
migration run), so this is belt-and-suspenders rather than the sole guarantee.

Revision ID: 0317
Revises: 0316
"""

import os
import re

from alembic import op

revision = "0317"
down_revision = "0316"
branch_labels = None
depends_on = None

_PG_IDENT_RE = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")


def _quoted_schema() -> str:
    """Validate the operator-config schema name (it's interpolated into DDL,
    not bindable) and return it quoted."""
    schema = os.environ.get("LODGE_ICEBERG_CATALOG_SCHEMA", "iceberg_catalog")
    if not _PG_IDENT_RE.fullmatch(schema):
        raise ValueError(f"Invalid iceberg_catalog_schema: {schema!r}")
    escaped = schema.replace('"', '""')
    return f'"{escaped}"'


def upgrade() -> None:
    op.execute(f"CREATE SCHEMA IF NOT EXISTS {_quoted_schema()}")


def downgrade() -> None:
    # CASCADE drops PyIceberg's catalog bookkeeping tables (the table ->
    # metadata-location pointers). Iceberg DATA files in object storage are
    # NOT touched by this; rolling the feature back simply forgets the table
    # registrations.
    op.execute(f"DROP SCHEMA IF EXISTS {_quoted_schema()} CASCADE")
