"""Find the access tuples that govern a project through an index.

Seven access functions asked "which tuples govern this project?" by calling
``lodge_access_project_governs`` on every row of ``access_tuples``. That
function is a definer function, so the planner cannot see inside it and scans
the whole table. The
bundle access trigger runs the probe once per bundle row, so materializing a
mapping with thousands of relationship bundles could hit the statement timeout.

``lodge_private.governing_tuple_ids`` returns the same tuples. A tuple can only
govern a project when it belongs to that project or, while the project shares
tuples, to the project's access scope. Both are indexed lookups, and
``lodge_access_project_governs`` still decides each candidate, so it stays the
authority on which tuples count. The seven functions now read that set.

Revision ID: 0870_governing_tuple_index
Revises: 0869_connection_error_repair
"""

from alembic import op
from sqlalchemy import text

from backend.migrations.tenant_access_patches import Edit, apply

revision = "0870_governing_tuple_index"
down_revision = "0869_connection_error_repair"
branch_labels = None
depends_on = None

_INDEX = "ix_access_tuples_project_id"
_HELPER = "lodge_private.governing_tuple_ids(uuid)"
_CREATE_HELPER = """
CREATE OR REPLACE FUNCTION lodge_private.governing_tuple_ids(p_project uuid)
RETURNS SETOF uuid LANGUAGE sql STABLE SECURITY DEFINER ROWS 10
SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT t.id FROM public.access_tuples t
    WHERE (t.project_id = p_project
           OR t.tenant_id = (
               SELECT public.lodge_access_scope(p_project)
               WHERE EXISTS (SELECT 1 FROM lodge_private.access_shared_tuple_projects s
                             WHERE s.project_id = p_project)))
      AND public.lodge_access_project_governs(t.tenant_id, t.project_id, p_project)
$fn$;
REVOKE ALL ON FUNCTION lodge_private.governing_tuple_ids(uuid) FROM PUBLIC;
"""


def _swap(project: str) -> tuple[str, str]:
    return (
        f"public.lodge_access_project_governs(t.tenant_id, t.project_id, {project})",
        f"t.id IN (SELECT lodge_private.governing_tuple_ids({project}))",
    )


_SUMMARY = (
    "SELECT DISTINCT t.id FROM public.access_tuples t JOIN LATERAL "
    "(SELECT public.lodge_access_project_governs(t.tenant_id, t.project_id, p_project) "
    "AS allowed OFFSET 0) governed ON governed.allowed",
    "SELECT lodge_private.governing_tuple_ids(p_project) AS id",
)
# function -> ((old, new), occurrences)
_SWAPS = {
    "lodge_private.stamp_bundle_access()": (_swap("NEW.project_id"), 1),
    "lodge_private.on_entity_insert_bundle_access()": (_swap("batch.project_id"), 1),
    "public.lodge_project_has_access_tuples(uuid)": (_swap("p_project"), 1),
    "public.lodge_project_unrestricted_access(uuid)": (_swap("p_project"), 1),
    "public.lodge_project_copy_complete(uuid)": (_swap("p_project"), 1),
    "public.lodge_model_history_review_floor(uuid)": (_swap("r.project_id"), 2),
    "public.lodge_summary_inputs_open(uuid)": (_SUMMARY, 1),
}


def _rewrite(*, forward: bool) -> None:
    connection = op.get_bind()
    for signature, ((old, new), count) in _SWAPS.items():
        edit = Edit(old, new, count) if forward else Edit(new, old, count)
        definition = connection.scalar(
            text("SELECT pg_get_functiondef(CAST(:s AS regprocedure))"), {"s": signature}
        )
        connection.exec_driver_sql(apply(signature, definition, (edit,)))


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.create_index(
            _INDEX,
            "access_tuples",
            ["project_id"],
            postgresql_concurrently=True,
            if_not_exists=True,
        )
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(_CREATE_HELPER)
    _rewrite(forward=True)


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    _rewrite(forward=False)
    op.execute(f"DROP FUNCTION {_HELPER}")
    with op.get_context().autocommit_block():
        op.drop_index(
            _INDEX,
            table_name="access_tuples",
            postgresql_concurrently=True,
            if_exists=True,
        )
