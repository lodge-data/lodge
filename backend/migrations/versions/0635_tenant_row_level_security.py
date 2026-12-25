"""Police every tenant table with Postgres row-level security.

Stage 1 of moving tenant isolation into the database (stage 0, migration 0630
and the runtime role split, made the application connect as a role that
policies bind). See ``backend/core/db/tenant_policies.py`` for what each table
kind allows and why, and ``backend/core/db/tenant_backfill.py`` for the rows
whose tenant is corrected first.

Order:

1. Backfill: rows whose tenant contradicts their parent's, or that have none
   while their parent has one, take the parent's tenant. Every change is
   recorded in ``tenant_backfill_ledger`` so the downgrade restores it.
2. Per table, in its own short transaction retried on lock timeouts: default
   ``tenant_id`` to the caller's tenant, enable row security, create the policy.
3. The ontology relationship views run as the caller, so the policies apply
   through them too.

Downgrade removes the policies, defaults and view setting, then reverts the
backfill from the ledger.
"""

from __future__ import annotations

from alembic import op

from backend.core.db.tenant_backfill import (
    LEDGER_TABLE,
    revert_tenant_backfill,
    run_tenant_backfill,
)
from backend.core.db.tenant_policies import (
    install_statements,
    policed,
    tenant_tables,
    uninstall_statements,
    view_statements,
)
from backend.migrations.lock_retry import execute_with_lock_retries

revision = "0635"
down_revision = "0634"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.get_context().autocommit_block():
        run_tenant_backfill(op.get_bind())
    tables = policed(tenant_tables(op.get_bind()))
    execute_with_lock_retries(op, [";\n".join(install_statements(table)) for table in tables])
    execute_with_lock_retries(op, view_statements(security_invoker=True))


def downgrade() -> None:
    execute_with_lock_retries(op, view_statements(security_invoker=False))
    tables = policed(tenant_tables(op.get_bind()))
    execute_with_lock_retries(op, [";\n".join(uninstall_statements(table)) for table in tables])
    with op.get_context().autocommit_block():
        connection = op.get_bind()
        revert_tenant_backfill(connection)
        connection.exec_driver_sql(f"DROP TABLE IF EXISTS {LEDGER_TABLE}")
