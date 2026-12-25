"""Let the runtime ask whether retried source propagation is still current."""

from alembic import op

revision = "0815"
down_revision = "0814"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # The runtime cannot reference lodge_private even in a branch that never
    # runs, so retry asks this question instead of reading the generations.
    # It answers only an owner caller or a transaction already admitted to
    # change that job, so it reveals nothing the caller could not act on.
    op.execute("""
        CREATE FUNCTION public.lodge_access_retry_generation_current(p_work uuid)
        RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path=pg_catalog,public,pg_temp AS $fn$
            SELECT EXISTS(SELECT 1 FROM public.access_work w
                JOIN lodge_private.access_source_generations g ON g.work_id=w.id
                JOIN lodge_private.access_source_heads h ON h.adapter=g.adapter
                    AND h.root_source_id=g.root_source_id AND h.current_generation=g.id
                    AND h.source_epoch=g.source_epoch
                WHERE w.id=p_work AND w.kind='source_propagate' AND g.published_at IS NULL
                    AND (coalesce(lodge_private.history_caller_is_privileged(),false)
                        OR public.lodge_access_admin_write_allowed(
                            w.project_id,'jobs',w.id::text)))
        $fn$;
        REVOKE ALL ON FUNCTION public.lodge_access_retry_generation_current(uuid) FROM PUBLIC;
        DO $grants$ BEGIN
            IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='lodge_app') THEN
                GRANT EXECUTE ON FUNCTION public.lodge_access_retry_generation_current(uuid)
                    TO lodge_app;
            END IF;
        END $grants$;
    """)


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS public.lodge_access_retry_generation_current(uuid)")
