-- Per-input change journal for viewer-keyed hosted-app read caching.
--
-- A hosted app's reads run as the viewer under row-level security, so a cached
-- response is valid only while every table its handler and its policies read is
-- unchanged. Each committed statement that writes such a table appends one row
-- per affected project and input; a reader takes (max(id), count(*)) per input,
-- so any later commit, including one that took a lower id and committed late,
-- changes the version.
CREATE TABLE IF NOT EXISTS lodge_private.read_input_changes (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    project_id uuid NOT NULL,
    input text NOT NULL,
    xact_id bigint NOT NULL DEFAULT (pg_current_xact_id()::text)::bigint,
    -- INCLUDE (id): the fence reads max(id) and count(*) per input index-only.
    UNIQUE (project_id, input, xact_id) INCLUDE (id)
);
ALTER TABLE lodge_private.read_input_changes ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON lodge_private.read_input_changes FROM PUBLIC;

-- The tables the policy clock does not cover, or covers only for project-owned
-- rows (type definitions may be shared across a tenant). Modes:
--   project            the row's project_id
--   project_or_tenant  the row's project_id, or every project of its tenant
--   publication        the project of the row's publication_id
CREATE OR REPLACE FUNCTION lodge_private.read_input_changed() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE rows_sql text; projects_sql text;
BEGIN
    IF TG_OP='TRUNCATE' THEN
        projects_sql:='SELECT id FROM public.projects';
    ELSE
        rows_sql:=CASE TG_OP WHEN 'INSERT' THEN 'SELECT * FROM read_input_new'
            WHEN 'DELETE' THEN 'SELECT * FROM read_input_old'
            ELSE 'SELECT * FROM read_input_new UNION ALL SELECT * FROM read_input_old' END;
        projects_sql:=CASE TG_ARGV[0]
            WHEN 'project' THEN
                'SELECT project_id FROM ('||rows_sql||') changed WHERE project_id IS NOT NULL'
            WHEN 'project_or_tenant' THEN
                'SELECT project_id FROM ('||rows_sql||') changed WHERE project_id IS NOT NULL '
                ||'UNION SELECT p.id FROM public.projects p JOIN ('||rows_sql||') changed '
                ||'ON changed.project_id IS NULL AND (changed.tenant_id IS NULL '
                ||'OR p.tenant_id=changed.tenant_id)'
            WHEN 'publication' THEN
                'SELECT p.project_id FROM ('||rows_sql||') changed '
                ||'JOIN public.public_app_publications p ON p.id=changed.publication_id'
        END;
        IF projects_sql IS NULL THEN
            RAISE EXCEPTION 'Unknown read input mode %', TG_ARGV[0];
        END IF;
    END IF;
    EXECUTE 'INSERT INTO lodge_private.read_input_changes(project_id,input) '
        ||'SELECT DISTINCT touched.project_id,$1 FROM ('||projects_sql||') touched(project_id) '
        ||'WHERE touched.project_id IS NOT NULL '
        ||'ON CONFLICT (project_id,input,xact_id) DO NOTHING'
        USING TG_TABLE_SCHEMA||'.'||TG_TABLE_NAME;
    RETURN NULL;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.read_input_changed() FROM PUBLIC;

-- The policy clock's trigger also journals each input it observes, so the
-- tables it already versions need no second trigger.
CREATE OR REPLACE FUNCTION lodge_private.network_analysis_changed() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE rows_sql text; projects_sql text; changes text;
BEGIN
    IF TG_OP='TRUNCATE' THEN
        projects_sql:='SELECT id FROM public.projects';
    ELSE
        rows_sql:=CASE TG_OP WHEN 'INSERT' THEN 'SELECT * FROM analysis_new'
            WHEN 'DELETE' THEN 'SELECT * FROM analysis_old'
            ELSE 'SELECT * FROM analysis_new UNION ALL SELECT * FROM analysis_old' END;
        IF TG_OP='UPDATE' AND TG_TABLE_NAME IN ('users','projects','tenants','asset_embed_tokens') THEN
            changes:=CASE TG_TABLE_NAME
                WHEN 'users' THEN '(n.is_active,n.is_admin,n.tenant_id,n.email,n.us_person_certified) IS DISTINCT FROM (o.is_active,o.is_admin,o.tenant_id,o.email,o.us_person_certified)'
                WHEN 'projects' THEN '(n.owner_id,n.tenant_id,n.active_entity_graph_revision_id,n.irb_metadata,n.export_controls,n.ferpa_protected) IS DISTINCT FROM (o.owner_id,o.tenant_id,o.active_entity_graph_revision_id,o.irb_metadata,o.export_controls,o.ferpa_protected)'
                WHEN 'asset_embed_tokens' THEN '(n.asset_kind,n.asset_id,n.tenant_id,n.content_mode,n.revoked_at,n.expires_at,n.max_views) IS DISTINCT FROM (o.asset_kind,o.asset_id,o.tenant_id,o.content_mode,o.revoked_at,o.expires_at,o.max_views)'
                ELSE '(n.status,n.deleted_at) IS DISTINCT FROM (o.status,o.deleted_at)' END;
            rows_sql:='SELECT n.* FROM analysis_new n JOIN analysis_old o USING(id) WHERE '||changes
                ||' UNION ALL SELECT o.* FROM analysis_new n JOIN analysis_old o USING(id) WHERE '||changes;
        END IF;
        projects_sql:=CASE TG_ARGV[0]
            WHEN 'project' THEN 'SELECT DISTINCT project_id FROM ('||rows_sql||') changed WHERE project_id IS NOT NULL'
            WHEN 'self' THEN 'SELECT DISTINCT id FROM ('||rows_sql||') changed'
            WHEN 'projection' THEN 'SELECT DISTINCT p.project_id FROM ('||rows_sql||') changed '
                ||'JOIN public.network_graph_projections p ON p.id=changed.projection_id'
            WHEN 'revision' THEN 'SELECT DISTINCT r.project_id FROM ('||rows_sql||') changed '
                ||'JOIN public.entity_graph_revisions r ON r.id=changed.revision_id'
            WHEN 'contribution' THEN 'SELECT DISTINCT c.project_id FROM ('||rows_sql||') changed '
                ||'JOIN public.entity_tabular_contributions c ON c.id=changed.entity_tabular_contribution_id'
            ELSE 'SELECT DISTINCT p.id FROM public.projects p JOIN ('||rows_sql||') changed '
                ||'ON (to_jsonb(changed)->>''tenant_id'') IS NULL '
                ||'OR p.tenant_id=(to_jsonb(changed)->>''tenant_id'')::uuid'
        END;
    END IF;
    -- One append per affected project and SQL statement. MVCC restores the
    -- exact prior clock on rollback; no row's version chain grows on conflict.
    -- The same projects are journaled once per transaction under this input.
    EXECUTE 'WITH clocked AS (INSERT INTO lodge_private.network_analysis_changes(project_id) '
        ||projects_sql||' RETURNING project_id) '
        ||'INSERT INTO lodge_private.read_input_changes(project_id,input) '
        ||'SELECT DISTINCT project_id,$1 FROM clocked '
        ||'ON CONFLICT (project_id,input,xact_id) DO NOTHING'
        USING TG_TABLE_SCHEMA||'.'||TG_TABLE_NAME;
    RETURN NULL;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.network_analysis_changed() FROM PUBLIC;

-- Whether every named input is journaled: each has its insert, update, delete
-- and truncate statement triggers enabled on one of the two journaling
-- functions. Changes only by DDL, so callers ask rarely.
CREATE OR REPLACE FUNCTION public.lodge_public_app_read_inputs_journaled(p_inputs text[])
RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER
SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT position('read_input_changes' IN
               pg_get_functiondef('lodge_private.network_analysis_changed()'::regprocedure)) > 0
       AND NOT EXISTS (
        SELECT 1 FROM unnest(p_inputs) AS required(name)
        WHERE to_regclass(required.name) IS NULL
           OR (SELECT count(DISTINCT t.tgtype & 60) FROM pg_trigger t
               WHERE t.tgrelid = to_regclass(required.name)
                 AND NOT t.tgisinternal AND t.tgenabled IN ('O','A')
                 AND t.tgfoid IN ('lodge_private.network_analysis_changed()'::regprocedure,
                                  'lodge_private.read_input_changed()'::regprocedure)
              ) < 4)
$fn$;
REVOKE ALL ON FUNCTION public.lodge_public_app_read_inputs_journaled(text[]) FROM PUBLIC;

-- The version a viewer-keyed hosted-app read is computed at, or NULL when the
-- read must be computed every time:
--   * the project is FERPA-protected or carries IRB or export-control metadata
--     (each read records a disclosure or checks a protocol that can lapse);
--   * the project links to another project's records, whose access and data
--     this project's journal does not see;
--   * this transaction has itself written an input (its uncommitted rows are
--     visible to it and share one journal row with writes still to come).
-- Otherwise a digest of the project's active graph revision and of the
-- (max(id), count) of every named input's journal rows.
CREATE OR REPLACE FUNCTION public.lodge_public_app_read_fence(p_project uuid, p_inputs text[])
RETURNS text LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE
    found_project record;
    versions text;
    current_xact bigint := (pg_current_xact_id_if_assigned()::text)::bigint;
BEGIN
    SELECT p.active_entity_graph_revision_id AS revision, p.ferpa_protected,
           p.irb_metadata, p.export_controls
      INTO found_project FROM public.projects p WHERE p.id = p_project;
    IF NOT FOUND
       OR coalesce(found_project.ferpa_protected, false)
       OR coalesce(found_project.irb_metadata, 'null'::jsonb) <> 'null'::jsonb
       OR coalesce(found_project.export_controls, 'null'::jsonb) <> 'null'::jsonb THEN
        RETURN NULL;
    END IF;
    IF public.lodge_project_has_cross_project_links(p_project) THEN
        RETURN NULL;
    END IF;
    IF current_xact IS NOT NULL AND EXISTS (
        SELECT 1 FROM lodge_private.read_input_changes
        WHERE project_id = p_project AND xact_id = current_xact
    ) THEN
        RETURN NULL;
    END IF;
    SELECT string_agg(v.input || '=' || v.top || '.' || v.changes, ',' ORDER BY v.input)
      INTO versions
      FROM (
        SELECT input, max(id) AS top, count(*) AS changes
        FROM lodge_private.read_input_changes
        WHERE project_id = p_project AND input = ANY (p_inputs)
        GROUP BY input
      ) v;
    RETURN encode(public.digest(convert_to(jsonb_build_array(
        'public-app-read-v1', p_project, found_project.revision, coalesce(versions, '')
    )::text, 'UTF8'), 'sha256'), 'hex');
END
$fn$;
REVOKE ALL ON FUNCTION public.lodge_public_app_read_fence(uuid, text[]) FROM PUBLIC;

-- Replace a busy project's rows of one input with one new row. The new row has
-- the highest id the project has had, so compaction can only cost a cached
-- response its validity, never make a stale one valid.
CREATE OR REPLACE FUNCTION public.lodge_compact_public_app_read_inputs(p_threshold integer)
RETURNS integer LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE compacted integer;
BEGIN
    IF NOT pg_try_advisory_xact_lock(hashtextextended('read_input_changes_compaction', 0)) THEN
        RETURN 0;
    END IF;
    WITH busy AS (
        SELECT project_id, input, max(id) AS top
        FROM lodge_private.read_input_changes
        GROUP BY project_id, input
        HAVING count(*) > p_threshold
    ),
    removed AS (
        DELETE FROM lodge_private.read_input_changes log
        USING busy
        WHERE log.project_id = busy.project_id AND log.input = busy.input AND log.id <= busy.top
        RETURNING log.project_id, log.input
    ),
    replaced AS (
        INSERT INTO lodge_private.read_input_changes(project_id, input)
        SELECT DISTINCT project_id, input FROM removed
        ON CONFLICT (project_id, input, xact_id) DO NOTHING
        RETURNING 1
    )
    SELECT count(*) INTO compacted FROM replaced;
    RETURN compacted;
END
$fn$;
REVOKE ALL ON FUNCTION public.lodge_compact_public_app_read_inputs(integer) FROM PUBLIC;

DO $grants$ BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'lodge_app') THEN
        GRANT EXECUTE ON FUNCTION public.lodge_public_app_read_fence(uuid, text[]) TO lodge_app;
        GRANT EXECUTE ON FUNCTION public.lodge_public_app_read_inputs_journaled(text[]) TO lodge_app;
        GRANT EXECUTE ON FUNCTION public.lodge_compact_public_app_read_inputs(integer) TO lodge_app;
    END IF;
END $grants$;
