-- Tenant access vocabulary, activation half: qualified keys, tenant-wide
-- guards and unification. Runs only once every container runs the new release.

-- A project that reuses a tuple another project of its tenant administers is
-- governed by it, so fences asking "does this project hold tuples" must see it.
-- @step
CREATE TABLE IF NOT EXISTS lodge_private.access_shared_tuple_projects (
    project_id uuid PRIMARY KEY REFERENCES public.projects(id) ON DELETE CASCADE,
    noted_at timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE lodge_private.access_shared_tuple_projects ENABLE ROW LEVEL SECURITY;

-- Private schema: the runtime role has no access to it, and only definer
-- functions and migrations call these.
-- @step
CREATE OR REPLACE FUNCTION lodge_private.note_shared_tuples(p_project uuid) RETURNS void
LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
    INSERT INTO lodge_private.access_shared_tuple_projects(project_id) VALUES (p_project)
    ON CONFLICT DO NOTHING
$fn$;

-- Callable by the runtime role from the invoker intern function. It records only what
-- is true (the tuple belongs to another project of the caller's tenant), so it cannot
-- be used to mark a project that shares nothing.
-- @step
CREATE OR REPLACE FUNCTION public.lodge_access_note_tuple_use(p_project uuid, p_tuple uuid)
RETURNS void LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
    INSERT INTO lodge_private.access_shared_tuple_projects(project_id)
    SELECT p_project WHERE public.lodge_access_scope(p_project) IS NOT NULL
      AND EXISTS (
        SELECT 1 FROM public.access_tuples t
        WHERE t.id = p_tuple AND t.project_id <> p_project
          AND public.lodge_access_in_scope(t.tenant_id, t.project_id, p_project))
    ON CONFLICT DO NOTHING
$fn$;

-- Whether moving a project to another tenant would cut vocabulary or tuples it shares.
-- @step
CREATE OR REPLACE FUNCTION public.lodge_access_project_shares_vocabulary(p_project uuid)
RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT EXISTS (SELECT 1 FROM lodge_private.access_shared_tuple_projects s
                   WHERE s.project_id = p_project)
        OR EXISTS (SELECT 1 FROM public.access_dimension_names n
                   JOIN public.access_dimensions d ON d.id = n.dimension_id
                   WHERE (n.project_id = p_project AND d.project_id <> p_project)
                      OR (d.project_id = p_project AND n.project_id <> p_project))
        OR (EXISTS (SELECT 1 FROM public.access_tuples t WHERE t.project_id = p_project)
            AND EXISTS (SELECT 1 FROM lodge_private.access_shared_tuple_projects s
                        JOIN public.projects q ON q.id = s.project_id
                        JOIN public.projects me ON me.id = p_project
                        WHERE s.project_id <> p_project
                          AND coalesce(q.tenant_id, q.id) = coalesce(me.tenant_id, me.id)))
$fn$;

-- @step
CREATE OR REPLACE FUNCTION public.lodge_access_project_governs(
    p_tuple_tenant uuid, p_tuple_project uuid, p_project uuid
) RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT p_tuple_project = p_project OR (
        EXISTS (SELECT 1 FROM lodge_private.access_shared_tuple_projects s
                WHERE s.project_id = p_project)
        AND public.lodge_access_in_scope(p_tuple_tenant, p_tuple_project, p_project))
$fn$;


-- A rewrite of vocabulary identity (unifying dimensions, qualifying keys) is
-- announced with a token only the rewriting transaction holds, so no other
-- session can switch the guards off by setting a configuration value.
-- @step
CREATE TABLE IF NOT EXISTS lodge_private.access_rewrite_tokens (
    xid text PRIMARY KEY,
    token uuid NOT NULL DEFAULT gen_random_uuid()
);
ALTER TABLE lodge_private.access_rewrite_tokens ENABLE ROW LEVEL SECURITY;

-- @step
CREATE OR REPLACE FUNCTION lodge_private.begin_access_rewrite() RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    minted uuid := gen_random_uuid();
BEGIN
    INSERT INTO lodge_private.access_rewrite_tokens(xid, token)
    VALUES (pg_current_xact_id()::text, minted)
    ON CONFLICT (xid) DO UPDATE SET token = EXCLUDED.token;
    PERFORM set_config('lodge.access_vocabulary_rewrite', minted::text, true);
END
$fn$;

-- @step
CREATE OR REPLACE FUNCTION lodge_private.end_access_rewrite() RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    DELETE FROM lodge_private.access_rewrite_tokens WHERE xid = pg_current_xact_id()::text;
    PERFORM set_config('lodge.access_vocabulary_rewrite', '', true);
END
$fn$;

-- The guards ask this as the runtime role. It only reports whether this
-- transaction announced a rewrite; it cannot start one.
-- @step
CREATE OR REPLACE FUNCTION public.lodge_access_vocabulary_rewrite() RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT EXISTS (
        SELECT 1 FROM lodge_private.access_rewrite_tokens t
        WHERE t.xid = pg_current_xact_id_if_assigned()::text
          AND t.token::text = current_setting('lodge.access_vocabulary_rewrite', true))
$fn$;


-- @step
CREATE OR REPLACE FUNCTION public.lodge_access_dimension_qualify() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    prefixed boolean := NEW.key ~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/';
BEGIN
    IF NEW.qualified THEN
        IF NOT prefixed THEN
            NEW.key := public.lodge_access_qualify(NEW.project_id, NEW.key);
        ELSIF left(NEW.key, 36) <> NEW.project_id::text THEN
            RAISE EXCEPTION 'a project key names its own project' USING ERRCODE = '23514';
        END IF;
    ELSIF prefixed THEN
        RAISE EXCEPTION 'a tenant key cannot look like a project key' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END
$fn$;
-- @step
CREATE OR REPLACE TRIGGER lodge_access_dimension_qualify BEFORE INSERT ON public.access_dimensions
    FOR EACH ROW EXECUTE FUNCTION public.lodge_access_dimension_qualify();


-- Every tuple, key and grant of a scope shares one visibility cache, so tuple
-- creation and grant replacement serialize on the scope, not the project. A
-- caller may only lock its own tenant (or a tenantless project's own scope).
-- @step
CREATE OR REPLACE FUNCTION public.lodge_access_lock_scope(p_scope uuid) RETURNS void
LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    IF nullif(current_setting('lodge.tenant_id', true), '') IS NOT NULL
       AND p_scope IS DISTINCT FROM nullif(current_setting('lodge.tenant_id', true), '')::uuid
       AND NOT EXISTS (SELECT 1 FROM public.projects p WHERE p.id = p_scope AND p.tenant_id IS NULL)
    THEN
        RAISE EXCEPTION 'access scope is outside the caller organization' USING ERRCODE = '42501';
    END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended('access-vocabulary:' || p_scope::text, 1963));
END
$fn$;

-- A row that records an access requirement may only name tuples of its own
-- project's vocabulary scope. The tuple references no longer carry the project,
-- so this keeps a tuple of another organization from being attached to a row.
-- @step
CREATE OR REPLACE FUNCTION public.lodge_access_tuple_scope_guard() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    column_name text;
    tuple uuid;
    row_project uuid := (to_jsonb(NEW)->>'project_id')::uuid;
BEGIN
    FOREACH column_name IN ARRAY TG_ARGV LOOP
        tuple := (to_jsonb(NEW)->>column_name)::uuid;
        IF tuple IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM public.access_tuples t WHERE t.id = tuple
              AND (t.project_id = row_project
                   OR public.lodge_access_in_scope(t.tenant_id, t.project_id, row_project))
        ) THEN
            RAISE EXCEPTION 'access requirement belongs to another organization'
                USING ERRCODE = '23514';
        END IF;
    END LOOP;
    RETURN NEW;
END
$fn$;
