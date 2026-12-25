"""Let tenants read deployment-wide broadcasts and global custom-field schemas.

Migration 0635 classified ``broadcast_messages`` as a project table and
``asset_custom_field_schemas`` as a strict one. Neither admits a row with no
tenant to a tenant caller unless it sits in one of their projects, but both
tables hold deliberate deployment rows with no tenant and no project: a
system-wide broadcast and a global field definition. Under the runtime role
those never reached tenant users, though the routes were written to show them.

Both are now catalog tables (``tenant_policies.CATALOG_TABLES``): rows with no
tenant are readable by every tenant and writable by none of them, tenant rows
stay private. Catalog tables carry no ``tenant_id`` column default, so the one
the previous kind installed is dropped (the ORM insert hook still stamps the
ambient tenant). Each table's statements run as one short transaction with the
lock-retry helper, so the table is never unpoliced and a busy table cannot
queue reads behind the policy swap.
"""

from __future__ import annotations

from alembic import op

from backend.core.db import tenant_policies
from backend.core.db.tenant_policies import (
    CALLER_TENANT_SQL,
    install_statements,
    policed,
    tenant_tables,
)
from backend.migrations.lock_retry import execute_with_lock_retries

revision = "0641"
down_revision = "0640"
branch_labels = None
depends_on = None

_TABLES = ("broadcast_messages", "asset_custom_field_schemas")


def _steps(*, drop_default: bool) -> list[str]:
    steps = []
    for table in policed(tenant_tables(op.get_bind())):
        if table.name not in _TABLES:
            continue
        statements = [
            statement
            for statement in install_statements(table)
            if statement.startswith(("DROP POLICY", "CREATE POLICY", "ALTER TABLE"))
            and "SET DEFAULT" not in statement
        ]
        default = (
            f"ALTER TABLE {table.name} ALTER COLUMN tenant_id DROP DEFAULT"
            if drop_default
            else f"ALTER TABLE {table.name} ALTER COLUMN tenant_id SET DEFAULT {CALLER_TENANT_SQL}"
        )
        steps.append(";\n".join([default, *statements]))
    return steps


def upgrade() -> None:
    execute_with_lock_retries(op, _steps(drop_default=True))


def downgrade() -> None:
    # Re-derive the previous kinds by removing the two from the catalog for the
    # duration of the downgrade, so the restored policies are exactly 0635's.
    saved = {name: tenant_policies.CATALOG_TABLES.pop(name) for name in _TABLES}
    try:
        execute_with_lock_retries(op, _steps(drop_default=False))
    finally:
        tenant_policies.CATALOG_TABLES.update(saved)
