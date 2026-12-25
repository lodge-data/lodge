"""Reuse repeated access-scope decisions within a summary proof."""

from alembic import op

revision = "0832"
down_revision = "0831"
branch_labels = None
depends_on = None

_OLD = (
    "SELECT t.id FROM public.access_tuples t WHERE "
    "public.lodge_access_project_governs(t.tenant_id, t.project_id, p_project)"
)
# The helper remains the authority for project/tenant scope. The lateral
# boundary lets PostgreSQL memoize repeated decisions for the same tuple scope.
# IDs are unique; DISTINCT also permits an efficient indexed merge on PostgreSQL 16.
_NEW = (
    "SELECT DISTINCT t.id FROM public.access_tuples t JOIN LATERAL "
    "(SELECT public.lodge_access_project_governs(t.tenant_id, t.project_id, p_project) "
    "AS allowed OFFSET 0) governed ON governed.allowed"
)


def _replace(old: str, new: str) -> None:
    connection = op.get_bind()
    definition = connection.exec_driver_sql(
        "SELECT pg_get_functiondef('public.lodge_summary_inputs_open(uuid)'::regprocedure)"
    ).scalar_one()
    if definition.count(old) != 1:
        raise RuntimeError("Unexpected open-summary scope definition; refusing to change it")
    connection.exec_driver_sql(definition.replace(old, new))


def upgrade() -> None:
    _replace(_OLD, _NEW)


def downgrade() -> None:
    _replace(_NEW, _OLD)
