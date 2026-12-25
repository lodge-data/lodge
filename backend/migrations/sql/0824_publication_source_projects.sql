-- The projects a published app (hosted, or an external lapp_ registration) may read
-- beyond its own, as the policy sees them.
--
-- An app declares source projects (publication_source_projects). One is
-- readable only when all of these hold at the moment of the read:
--   * the source project agreed (status = 'approved'),
--   * the publication is live: not revoked, and its app workspace is a Main app
--     of the publication's project that is not archived,
--   * the source project is in the publication's tenant, so is the row, and the
--     transaction's tenant is that tenant,
--   * the publisher who declared it is an active user who still reads the source
--     project (principal_readable_projects is kept current by triggers, so losing
--     read takes effect on the next statement).
--
-- The publication comes from the transaction's own stamp, never from an argument:
-- lodge.viewer_publication_id (the publication id, or the external app's id) is
-- written by the serving runtime for the app a viewer opened, beside lodge.viewer_project_id, which must be that
-- publication's project. Only the principals that read through an app can get a
-- source this way. The function returns nothing at all for every other caller,
-- before it touches a table.
CREATE OR REPLACE FUNCTION public.lodge_viewer_source_projects()
RETURNS SETOF uuid LANGUAGE plpgsql STABLE SECURITY DEFINER ROWS 10
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    v_uuid constant text :=
        '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$';
    v_app_text text := NULLIF(current_setting('lodge.viewer_publication_id', true), '');
    v_project_text text := NULLIF(current_setting('lodge.viewer_project_id', true), '');
    v_tenant_text text := NULLIF(current_setting('lodge.tenant_id', true), '');
    v_publication uuid;
    v_project uuid;
    v_tenant uuid;
BEGIN
    IF current_setting('lodge.principal_kind', true) IS NULL
       OR current_setting('lodge.principal_kind', true) NOT IN ('guest', 'public_app', 'user') THEN
        RETURN;
    END IF;
    -- This function sits in every record policy, so a stamp that is not an id
    -- reads nothing here instead of failing the statement.
    IF v_app_text IS NULL OR v_app_text !~ v_uuid
       OR v_project_text IS NULL OR v_project_text !~ v_uuid
       OR (v_tenant_text IS NOT NULL AND v_tenant_text !~ v_uuid) THEN
        RETURN;
    END IF;
    v_publication := v_app_text::uuid;
    v_project := v_project_text::uuid;
    v_tenant := v_tenant_text::uuid;
    -- A hosted publication.
    RETURN QUERY
    SELECT s.source_project_id
    FROM public.publication_source_projects s
    JOIN public.public_app_publications p ON p.id = s.publication_id
    JOIN public.app_workspaces w ON w.id = p.app_workspace_id
    JOIN public.projects src ON src.id = s.source_project_id
    JOIN public.users publisher ON publisher.id = s.added_by AND publisher.is_active
    WHERE s.publication_id = v_publication
      AND p.project_id = v_project
      AND s.status = 'approved'
      AND s.revoked_at IS NULL
      AND p.revoked_at IS NULL
      AND w.archived_at IS NULL AND w.project_branch_id IS NULL
      AND w.project_id = p.project_id AND w.tenant_id IS NOT DISTINCT FROM p.tenant_id
      AND s.tenant_id IS NOT DISTINCT FROM p.tenant_id
      AND src.tenant_id IS NOT DISTINCT FROM p.tenant_id
      AND (p.tenant_id IS NULL OR p.tenant_id = v_tenant)
      AND EXISTS (
          SELECT 1 FROM public.principal_readable_projects r
          WHERE r.principal_kind = 'user' AND r.principal_id = s.added_by::text
            AND r.project_id = s.source_project_id
      );
    -- An external app registration: the same conditions, with the registration
    -- (not revoked, registered for the stamped project) in place of the publication.
    RETURN QUERY
    SELECT s.source_project_id
    FROM public.publication_source_projects s
    JOIN public.external_apps e ON e.id = s.external_app_id
    JOIN public.projects src ON src.id = s.source_project_id
    JOIN public.users publisher ON publisher.id = s.added_by AND publisher.is_active
    WHERE s.external_app_id = v_publication
      AND e.project_id = v_project
      AND s.status = 'approved'
      AND s.revoked_at IS NULL
      AND e.revoked_at IS NULL
      AND s.tenant_id IS NOT DISTINCT FROM e.tenant_id
      AND src.tenant_id IS NOT DISTINCT FROM e.tenant_id
      AND (e.tenant_id IS NULL OR e.tenant_id = v_tenant)
      AND EXISTS (
          SELECT 1 FROM public.principal_readable_projects r
          WHERE r.principal_kind = 'user' AND r.principal_id = s.added_by::text
            AND r.project_id = s.source_project_id
      );
END
$fn$;

DO $grant$
BEGIN
    REVOKE ALL ON FUNCTION public.lodge_viewer_source_projects() FROM PUBLIC;
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'lodge_app') THEN
        GRANT EXECUTE ON FUNCTION public.lodge_viewer_source_projects() TO lodge_app;
    END IF;
END
$grant$;

-- Whether a hosted publication is live: not revoked, and its app workspace is a Main
-- app of the publication's project that is not archived. The source project's managers
-- list and decide requests from apps whose workspace they cannot read, so the answer
-- comes from here and not from a read of the workspace. It answers one boolean for an id.
CREATE OR REPLACE FUNCTION public.lodge_publication_is_live(p_publication uuid)
RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT EXISTS (
        SELECT 1 FROM public.public_app_publications p
        JOIN public.app_workspaces w ON w.id = p.app_workspace_id
        WHERE p.id = p_publication AND p.revoked_at IS NULL
          AND w.archived_at IS NULL AND w.project_branch_id IS NULL
          AND w.project_id = p.project_id AND w.tenant_id IS NOT DISTINCT FROM p.tenant_id
    )
$fn$;
REVOKE ALL ON FUNCTION public.lodge_publication_is_live(uuid) FROM PUBLIC;
DO $grant$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'lodge_app') THEN
        GRANT EXECUTE ON FUNCTION public.lodge_publication_is_live(uuid) TO lodge_app;
    END IF;
END
$grant$;
