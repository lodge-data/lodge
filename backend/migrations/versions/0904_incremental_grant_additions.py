"""Adding a grant evaluates only tuples that can gain visibility.

Private Library creates add an owner grant. Rebuilding all of that person's
organization-wide visibility for each addition made even an empty create wait
seconds at commit. An addition cannot revoke visibility; evaluate requirements
that mention its keys or dimensions and retain the existing visible rows.
Updates and deletions still use the canonical full refresh.
"""

from alembic import op

revision = "0904_incremental_grant_additions"
down_revision = "0903_guest_password_sign_in"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("""
CREATE FUNCTION public.lodge_access_grants_added() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    principal record;
    patterns jsonb[];
BEGIN
    IF public.lodge_access_vocabulary_rewrite() THEN
        RETURN NULL;
    END IF;
    FOR principal IN
        SELECT coalesce(tenant_id, project_id) AS scope, principal_kind, principal_id,
               array_agg(DISTINCT key_id) FILTER (WHERE key_id IS NOT NULL) AS keys,
               array_agg(DISTINCT dimension_id)
                   FILTER (WHERE dimension_id IS NOT NULL) AS dimensions
        FROM new_grants
        GROUP BY coalesce(tenant_id, project_id), principal_kind, principal_id
        ORDER BY 1, 2, 3
    LOOP
        -- Same scope lock as tuple creation and grant revocation: whichever
        -- commits second sees the first one's grants/tuples before publishing.
        PERFORM public.lodge_access_lock_scope(principal.scope);
        patterns := ARRAY(
            SELECT jsonb_build_array(jsonb_build_object('dimension_id', d::text))
            FROM unnest(principal.dimensions) d
        ) || ARRAY(
            SELECT jsonb_build_array(jsonb_build_object(
                'acceptable_keys', jsonb_build_array(k::text)))
            FROM unnest(principal.keys) k
        );
        INSERT INTO public.principal_visible_tuples
            (tenant_id, project_id, principal_kind, principal_id, tuple_id)
        SELECT t.tenant_id, t.project_id, principal.principal_kind,
               principal.principal_id, t.id
        FROM public.access_tuples t
        WHERE (t.tenant_id = principal.scope
               OR (t.tenant_id IS NULL AND t.project_id = principal.scope))
          AND (t.markings && principal.keys OR t.scope_requirements @> ANY (patterns))
          AND lodge_private.tuple_allows_in_scope(
              principal.scope, t.scope_requirements, t.markings,
              principal.principal_kind, principal.principal_id)
        ON CONFLICT DO NOTHING;
    END LOOP;
    RETURN NULL;
END
$fn$
""")
    op.execute("REVOKE ALL ON FUNCTION public.lodge_access_grants_added() FROM PUBLIC")
    op.execute("""
CREATE OR REPLACE TRIGGER lodge_access_grants_inserted
AFTER INSERT ON public.access_principal_grants
REFERENCING NEW TABLE AS new_grants FOR EACH STATEMENT
EXECUTE FUNCTION public.lodge_access_grants_added()
""")


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("""
CREATE OR REPLACE TRIGGER lodge_access_grants_inserted
AFTER INSERT ON public.access_principal_grants
REFERENCING NEW TABLE AS new_grants FOR EACH STATEMENT
EXECUTE FUNCTION public.lodge_access_grants_changed()
""")
    op.execute("DROP FUNCTION public.lodge_access_grants_added()")
