"""Answer "can anything here be denied?" before listing what is denied.

An operation gate (``operation_gate.operation_admitted_sql``) passes every
candidate id of a project to ``lodge_denied_access_operations`` once per
statement. Public app reads always gate ``embed``, so each one first read every
entity or relationship of the project through row security to build that list.
In a large project that is thousands of entities per gate and three
gates per relationships page, although the project may have no operation rule on
entities or relationships at all and every probe returns nothing.

``lodge_access_operations_may_deny`` is true whenever the denial function could
return a row for that project, kind and operations: the caller has no access
principal, the project is outside the caller's tenant, the kind or an
operation is one the denial function refuses, or a record hold or an operation
rule contribution exists for them. The gate checks it first and only then
builds the candidate list, so the answer is unchanged and the list is built
only when it can matter. Both functions are ``STABLE`` and run inside one
statement, so they read the same snapshot.
"""

from alembic import op

revision = "0902_operation_denial_fast_path"
down_revision = "0901_inline_source_endpoints"
branch_labels = None
depends_on = None

_SIGNATURE = "public.lodge_access_operations_may_deny(uuid,text,text[])"


def upgrade() -> None:
    op.execute(
        """
CREATE FUNCTION public.lodge_access_operations_may_deny(
    p_project uuid, p_kind text, p_operations text[]
) RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER
SET search_path TO 'pg_catalog', 'public', 'pg_temp' AS $fn$
    SELECT p_operations IS NULL
        OR cardinality(p_operations) = 0
        OR NOT (p_operations <@ ARRAY['read','write','export','embed','agent','aggregate']::text[])
        OR lodge_private.access_asset_table(p_kind) IS NULL
        OR NOT public.lodge_has_access_principal()
        OR NOT EXISTS (
            SELECT 1 FROM public.projects p WHERE p.id = p_project AND (p.tenant_id IS NULL
                OR p.tenant_id = NULLIF(current_setting('lodge.tenant_id', true), '')::uuid)
        )
        OR EXISTS (
            SELECT 1 FROM lodge_private.access_record_holds h
            WHERE h.project_id = p_project AND h.target_kind = p_kind
              AND h.operations && p_operations
        )
        OR EXISTS (
            SELECT 1 FROM lodge_private.operation_rule_contributions r
            WHERE r.project_id = p_project AND r.target_kind = p_kind
              AND r.operation = ANY(p_operations)
        )
$fn$
"""
    )
    op.execute(f"REVOKE ALL ON FUNCTION {_SIGNATURE} FROM PUBLIC")


def downgrade() -> None:
    op.execute(f"DROP FUNCTION {_SIGNATURE}")
