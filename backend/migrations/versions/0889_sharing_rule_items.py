"""Name the item behind each sharing rule, so Access control can group them.

Sharing an item writes one grant rule per recipient ("Shared with J Tilley",
"Editing shared with J Tilley"), and My files writes one for the owner. The
rule only records ``sharing:<source>:...``; which item the source belongs to
lives in ``lodge_private.access_sharing_decisions`` (or, for audiences saved
before 0707, ``access_retirement_sources``), which the app role cannot read.
The Rules tab therefore listed dozens of identically named rules with no way
to tell which item each one opens.

``lodge_access_sharing_rule_items`` returns, for one project in the caller's
tenant, each sharing rule's item kind and a physical asset id. A copied asset
shares one logical id across its instances, so the function answers with the
instance whose id is the logical id when it exists, else the lowest instance.
It answers only inside the caller's tenant (``lodge.tenant_id`` must be set
and match), and it returns ids only. The caller reads names through the ordinary row policies,
so an administrator never learns the name of an item they cannot open.

Revision ID: 0889_sharing_rule_items
Revises: 0888_access_serves_committed
"""

from alembic import op

revision = "0889_sharing_rule_items"
down_revision = "0888_access_serves_committed"
branch_labels = None
depends_on = None

_SIGNATURE = "public.lodge_access_sharing_rule_items(uuid)"

# The decision log had only its primary key, so finding a source's latest
# decision scanned every project's decisions.
_INDEX = """
CREATE INDEX IF NOT EXISTS ix_access_sharing_decisions_source
    ON lodge_private.access_sharing_decisions (project_id, source_id, recorded_at DESC)
"""

_FUNCTION = """
CREATE FUNCTION public.lodge_access_sharing_rule_items(p_project uuid)
RETURNS TABLE (rule_id uuid, asset_kind text, asset_id uuid)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
    WITH scope AS (
        SELECT p.id FROM public.projects p
        WHERE p.id = p_project
          AND p.tenant_id::text = current_setting('lodge.tenant_id', true)
    ), rules AS (
        SELECT r.id, split_part(r.managed_for, ':', 2)::uuid AS source_id
        FROM public.access_rules r JOIN scope s ON s.id = r.project_id
        WHERE r.kind = 'grant' AND split_part(r.managed_for, ':', 1) IN ('sharing', 'audience')
    ), decided AS (
        SELECT DISTINCT ON (d.source_id) d.source_id, d.target_kind, d.target_id
        FROM lodge_private.access_sharing_decisions d
        WHERE d.project_id = p_project AND d.source_id IN (SELECT source_id FROM rules)
        ORDER BY d.source_id, d.recorded_at DESC
    ), legacy AS (
        SELECT a.policy_id AS source_id, a.source_snapshot->>'asset_kind' AS target_kind,
               lodge_private.logical_access_target(p_project, a.source_snapshot->>'asset_kind',
                   (a.source_snapshot->>'asset_id')::uuid) AS target_id
        FROM lodge_private.access_retirement_sources a
        WHERE a.project_id = p_project AND a.source_kind = 'audience_policy'
          AND a.policy_id IN (SELECT source_id FROM rules)
          AND NOT EXISTS (SELECT 1 FROM decided t WHERE t.source_id = a.policy_id)
    ), found AS (
        SELECT * FROM decided UNION ALL SELECT * FROM legacy
    )
    SELECT r.id, f.target_kind, coalesce((
        SELECT i.asset_id FROM lodge_private.asset_access_instances i
        WHERE i.project_id = p_project AND i.asset_kind = f.target_kind
          AND i.logical_asset_id = f.target_id
        ORDER BY i.asset_id = f.target_id DESC, i.asset_id LIMIT 1
    ), f.target_id)
    FROM rules r JOIN found f ON f.source_id = r.source_id
$fn$;

REVOKE ALL ON FUNCTION public.lodge_access_sharing_rule_items(uuid) FROM PUBLIC;
DO $grant$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'lodge_app') THEN
    GRANT EXECUTE ON FUNCTION public.lodge_access_sharing_rule_items(uuid) TO lodge_app;
END IF; END $grant$;
"""


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(_INDEX)
    op.execute(_FUNCTION)


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(f"DROP FUNCTION {_SIGNATURE}")
    op.execute("DROP INDEX IF EXISTS lodge_private.ix_access_sharing_decisions_source")
