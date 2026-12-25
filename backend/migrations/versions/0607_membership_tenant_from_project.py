"""Align project membership tenants with their project's tenant.

A membership's tenant is its project's tenant, and member lookups now match on
exactly that. Rows written without an ambient tenant scope (NULL) or under a
different ambient scope would otherwise stop resolving, so this repairs them
before the new lookups serve traffic. Both tables are small; each UPDATE runs
in its own short transaction with lock retries.

Revision ID: 0607
Revises: 0606
"""

from alembic import op

from backend.migrations.lock_retry import execute_with_lock_retries

revision = "0607"
down_revision = "0606"
branch_labels = None
depends_on = None


_ALIGN = """
UPDATE {table} m
SET tenant_id = p.tenant_id
FROM projects p
WHERE m.project_id = p.id
  AND m.tenant_id IS DISTINCT FROM p.tenant_id
"""


def upgrade() -> None:
    execute_with_lock_retries(
        op,
        [_ALIGN.format(table="project_members"), _ALIGN.format(table="project_group_members")],
    )


def downgrade() -> None:
    # Irreversible data repair: the misaligned tenants were artifacts of which
    # scope happened to be ambient at insert time and carried no meaning.
    pass
