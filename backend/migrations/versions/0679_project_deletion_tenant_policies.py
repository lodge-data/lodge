"""Apply tenant isolation to durable project deletion jobs.

Revision ID: 0679
Revises: 0678
"""

from alembic import op

from backend.core.db.tenant_policies import (
    install_statements,
    tenant_tables,
    uninstall_statements,
)

revision = "0679"
down_revision = "0678"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '10s'")
    for table in tenant_tables(op.get_bind()):
        if table.name == "project_deletions":
            for statement in install_statements(table):
                op.execute(statement)


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '10s'")
    for table in tenant_tables(op.get_bind()):
        if table.name == "project_deletions":
            for statement in uninstall_statements(table):
                op.execute(statement)
