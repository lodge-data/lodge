"""Check entity and datatable lineage endpoints inline in the edge policy.

``lodge_endpoint_access`` called the plpgsql ``lodge_asset_endpoint_visible``
twice per ``asset_edges`` row. Every call is its own executor run, so the
endpoint table's restrictive policies rebuilt their deny lists (pending access
projects, held records, visible tuples) on every edge of a row lineage scan.

The same ``EXISTS`` written into the policy runs as a subplan of the edge
query, so those uncorrelated deny lists are computed once per statement and
each row costs a primary-key probe. Only entities
and datatables, the endpoints of row lineage, are inlined. Every other kind
keeps the function: inlining all 25 kinds adds noticeable planning time to
each edge query. The endpoint's own invoker RLS still decides visibility.
"""

from alembic import op

from backend.migrations.lock_retry import execute_with_lock_retries

revision = "0779"
down_revision = "0778"
branch_labels = None
depends_on = None


def _inline_endpoint(kind: str, identity: str) -> str:
    return (
        f"CASE {kind} "
        f"WHEN 'entity' THEN EXISTS (SELECT 1 FROM public.entities e WHERE e.id = {identity}) "
        f"WHEN 'datatable' THEN EXISTS "
        f"(SELECT 1 FROM public.data_tables d WHERE d.id = {identity}) "
        f"ELSE lodge_asset_endpoint_visible({kind}, {identity}) END"
    )


def _function_endpoint(kind: str, identity: str) -> str:
    return f"lodge_asset_endpoint_visible({kind}, {identity})"


def _alter_policy(endpoint) -> str:
    predicate = (
        "(SELECT lodge_has_access_principal()) "
        f"AND ({endpoint('upstream_kind', 'upstream_id')}) "
        f"AND ({endpoint('downstream_kind', 'downstream_id')})"
    )
    return (
        f"ALTER POLICY lodge_endpoint_access ON asset_edges "
        f"USING ({predicate}) WITH CHECK ({predicate})"
    )


def upgrade() -> None:
    execute_with_lock_retries(op, [_alter_policy(_inline_endpoint)])


def downgrade() -> None:
    execute_with_lock_retries(op, [_alter_policy(_function_endpoint)])
