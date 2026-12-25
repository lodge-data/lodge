-- Tenant access vocabulary, additive half. Everything here is safe while the
-- previous release still runs: new helpers, a table of project name bindings
-- backfilled from the current keys, and a trigger that binds each dimension the
-- old code inserts. No existing function, constraint or key changes.
--
-- A vocabulary scope is the tenant. A project without a tenant is its own scope.

-- Whether a row of `p_tenant` is visible to the caller's organization: always
-- for a session with none (workers, migrations), else the caller's own or a
-- tenantless one. The definer helpers below answer only for such rows, so they
-- cannot be used to probe another organization's projects or dimensions.
CREATE OR REPLACE FUNCTION public.lodge_access_tenant_visible(p_tenant uuid) RETURNS boolean
LANGUAGE sql STABLE SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT nullif(current_setting('lodge.tenant_id', true), '') IS NULL OR p_tenant IS NULL
        OR p_tenant = nullif(current_setting('lodge.tenant_id', true), '')::uuid
$fn$;

CREATE OR REPLACE FUNCTION public.lodge_access_scope(p_project uuid) RETURNS uuid
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT coalesce(p.tenant_id, p.id) FROM public.projects p
    WHERE p.id = p_project AND public.lodge_access_tenant_visible(p.tenant_id)
$fn$;

-- A row of the access tables (tenant and project columns) belongs to the scope
-- of `p_scope_project`.
CREATE OR REPLACE FUNCTION public.lodge_access_in_scope(p_tenant uuid, p_project uuid, p_scope_project uuid)
RETURNS boolean LANGUAGE sql STABLE SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT p_tenant = public.lodge_access_scope(p_scope_project)
        OR (p_tenant IS NULL AND p_project = p_scope_project)
$fn$;


CREATE OR REPLACE FUNCTION public.lodge_access_qualify(p_project uuid, p_local text) RETURNS text
LANGUAGE sql IMMUTABLE PARALLEL SAFE SET search_path = pg_catalog AS $fn$
    SELECT p_project::text || '/' || p_local
$fn$;

CREATE OR REPLACE FUNCTION public.lodge_access_local_key(p_key text) RETURNS text
LANGUAGE sql IMMUTABLE PARALLEL SAFE SET search_path = pg_catalog AS $fn$
    SELECT regexp_replace(
        p_key, '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/', '')
$fn$;

-- @step
CREATE TABLE IF NOT EXISTS public.access_dimension_names (
    tenant_id uuid DEFAULT NULLIF(current_setting('lodge.tenant_id', true), '')::uuid,
    project_id uuid NOT NULL REFERENCES public.projects(id) ON DELETE CASCADE,
    name text NOT NULL CHECK (length(btrim(name)) > 0),
    dimension_id uuid NOT NULL REFERENCES public.access_dimensions(id) ON DELETE CASCADE,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (project_id, name)
);
CREATE INDEX IF NOT EXISTS ix_access_dimension_names_dimension ON public.access_dimension_names(dimension_id, project_id);
-- Closed until its policies exist: row security with no policy admits nobody.
ALTER TABLE public.access_dimension_names ENABLE ROW LEVEL SECURITY;

-- @step
-- Resolve a dimension by the name a project uses for it.
CREATE OR REPLACE FUNCTION public.lodge_access_dimension_id(p_project uuid, p_name text) RETURNS uuid
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT n.dimension_id FROM public.access_dimension_names n
    JOIN public.projects p ON p.id = n.project_id
    WHERE n.project_id = p_project AND n.name = p_name
      AND public.lodge_access_tenant_visible(p.tenant_id)
$fn$;

-- Whether a project may name a dimension in its rules, grants and authorities.
CREATE OR REPLACE FUNCTION public.lodge_access_dimension_in_project(p_dimension uuid, p_project uuid)
RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT EXISTS (
        SELECT 1 FROM public.access_dimension_names n
        JOIN public.projects p ON p.id = n.project_id
        WHERE n.dimension_id = p_dimension AND n.project_id = p_project
          AND public.lodge_access_tenant_visible(p.tenant_id)
    )
$fn$;

-- The same fact for a key, through its dimension.
CREATE OR REPLACE FUNCTION public.lodge_access_key_in_project(p_key uuid, p_project uuid)
RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT EXISTS (
        SELECT 1 FROM public.access_keys k
        JOIN public.access_dimension_names n ON n.dimension_id = k.dimension_id
        JOIN public.projects p ON p.id = n.project_id
        WHERE k.id = p_key AND n.project_id = p_project
          AND public.lodge_access_tenant_visible(p.tenant_id)
    )
$fn$;

-- @step
ALTER TABLE public.access_dimensions ADD COLUMN IF NOT EXISTS qualified boolean NOT NULL DEFAULT true;

-- @step
CREATE OR REPLACE FUNCTION public.lodge_access_dimension_bind() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    INSERT INTO public.access_dimension_names(tenant_id, project_id, name, dimension_id)
    VALUES (NEW.tenant_id, NEW.project_id, public.lodge_access_local_key(NEW.key), NEW.id);
    RETURN NULL;
END
$fn$;
REVOKE ALL ON FUNCTION public.lodge_access_dimension_bind() FROM PUBLIC;
CREATE OR REPLACE TRIGGER lodge_access_dimension_bind AFTER INSERT ON public.access_dimensions
    FOR EACH ROW EXECUTE FUNCTION public.lodge_access_dimension_bind();

-- @step
-- The name bindings follow the access tables: tenant isolation, writes only
-- through the definer functions above, reads only for access administrators.
ALTER TABLE public.access_dimension_names ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS lodge_tenant_isolation ON public.access_dimension_names;
CREATE POLICY lodge_tenant_isolation ON public.access_dimension_names AS PERMISSIVE FOR ALL USING (
    (SELECT COALESCE(current_setting('lodge.tenant_id', true), '') = '')
    OR tenant_id = (SELECT NULLIF(current_setting('lodge.tenant_id', true), '')::uuid)
    OR (tenant_id IS NULL AND project_id = ANY (ARRAY(
        SELECT owned.id FROM public.projects owned
        WHERE owned.tenant_id = (SELECT NULLIF(current_setting('lodge.tenant_id', true), '')::uuid)
           OR owned.tenant_id IS NULL))))
WITH CHECK (
    (SELECT COALESCE(current_setting('lodge.tenant_id', true), '') = '')
    OR tenant_id = (SELECT NULLIF(current_setting('lodge.tenant_id', true), '')::uuid)
    OR (tenant_id IS NULL AND project_id = ANY (ARRAY(
        SELECT owned.id FROM public.projects owned
        WHERE owned.tenant_id = (SELECT NULLIF(current_setting('lodge.tenant_id', true), '')::uuid)
           OR owned.tenant_id IS NULL))));
DROP POLICY IF EXISTS lodge_access_no_insert ON public.access_dimension_names;
CREATE POLICY lodge_access_no_insert ON public.access_dimension_names AS RESTRICTIVE
    FOR INSERT WITH CHECK (false);
DROP POLICY IF EXISTS lodge_access_no_update ON public.access_dimension_names;
CREATE POLICY lodge_access_no_update ON public.access_dimension_names AS RESTRICTIVE
    FOR UPDATE USING (false) WITH CHECK (false);
DROP POLICY IF EXISTS lodge_access_no_delete ON public.access_dimension_names;
CREATE POLICY lodge_access_no_delete ON public.access_dimension_names AS RESTRICTIVE
    FOR DELETE USING (false);
DROP POLICY IF EXISTS lodge_access_private ON public.access_dimension_names;
CREATE POLICY lodge_access_private ON public.access_dimension_names AS RESTRICTIVE
    FOR SELECT USING (public.lodge_access_admin_write_allowed(project_id, 'read', project_id::text));

