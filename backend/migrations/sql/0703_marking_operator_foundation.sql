-- migration: hot step
ALTER TABLE public.access_keys ADD COLUMN IF NOT EXISTS default_operations text[] NOT NULL
    DEFAULT ARRAY['read','write','export','embed','agent','aggregate'];
ALTER TABLE public.access_keys DROP CONSTRAINT IF EXISTS access_marking_operations_valid;
ALTER TABLE public.access_keys ADD CONSTRAINT access_marking_operations_valid CHECK(
    cardinality(default_operations)>0 AND default_operations <@ ARRAY['read','write','export','embed','agent','aggregate']::text[]);
-- migration: prepared schema
CREATE TABLE lodge_private.steward_markings (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id uuid NOT NULL,
    key_id uuid NOT NULL,
    target_kind text NOT NULL CHECK(lodge_private.access_asset_table(target_kind) IS NOT NULL),
    target_id uuid NOT NULL,
    property_name text NOT NULL DEFAULT '',
    operations text[] NOT NULL,
    assigned_by uuid NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    removed_by uuid,
    removed_at timestamptz
);
CREATE UNIQUE INDEX ux_steward_marking_active ON lodge_private.steward_markings
    (project_id,key_id,target_kind,target_id,property_name) WHERE removed_at IS NULL;
CREATE TABLE lodge_private.marking_operator_audit (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id uuid NOT NULL,
    actor_id uuid NOT NULL,
    operation text NOT NULL,
    decision jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
ALTER TABLE lodge_private.steward_markings ENABLE ROW LEVEL SECURITY;
ALTER TABLE lodge_private.marking_operator_audit ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON lodge_private.steward_markings,lodge_private.marking_operator_audit FROM PUBLIC;

CREATE FUNCTION lodge_private.key_action_authorized(p_project uuid,p_key uuid,p_actor uuid,p_action text)
RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER
SET search_path=pg_catalog,public,pg_temp AS $fn$
    WITH actor AS (
        SELECT u.id,u.is_admin,p.tenant_id FROM public.users u JOIN public.projects p ON p.id=p_project
        WHERE u.id=p_actor AND u.is_active
          AND (u.is_admin OR u.tenant_id IS NOT DISTINCT FROM p.tenant_id)
    ), groups AS (
        SELECT g.id FROM public.groups g JOIN public.group_members gm ON gm.group_id=g.id,actor a
        WHERE gm.user_id=a.id AND g.tenant_id IS NOT DISTINCT FROM a.tenant_id
          AND (gm.tenant_id IS NULL OR gm.tenant_id IS NOT DISTINCT FROM a.tenant_id)
    ), tenant_roles AS (
        SELECT r.* FROM public.role_definitions r JOIN public.tenant_role_grants t ON t.role_id=r.id,actor a
        WHERE t.tenant_id IS NOT DISTINCT FROM a.tenant_id
          AND (r.tenant_id IS NULL OR r.tenant_id IS NOT DISTINCT FROM a.tenant_id)
          AND r.project_id IS NULL AND (t.user_id=a.id OR t.group_id IN (SELECT id FROM groups))
    ), roles AS (
        SELECT id FROM tenant_roles
        UNION SELECT r.id FROM public.role_definitions r JOIN public.project_members m ON m.role_id=r.id,actor a
          WHERE m.project_id=p_project AND m.user_id=a.id
            AND (r.tenant_id IS NULL OR r.tenant_id IS NOT DISTINCT FROM a.tenant_id)
            AND (r.project_id IS NULL OR r.project_id=p_project)
        UNION SELECT r.id FROM public.role_definitions r JOIN public.project_group_members m ON m.role_id=r.id,actor a
          WHERE m.project_id=p_project AND m.group_id IN (SELECT id FROM groups)
            AND (r.tenant_id IS NULL OR r.tenant_id IS NOT DISTINCT FROM a.tenant_id)
            AND (r.project_id IS NULL OR r.project_id=p_project)
    )
    SELECT EXISTS(SELECT 1 FROM actor a JOIN public.access_keys k ON k.id=p_key AND k.project_id=p_project
        JOIN public.access_key_authorities auth ON auth.project_id=p_project AND auth.dimension_id=k.dimension_id
        WHERE CASE p_action WHEN 'assign' THEN auth.may_assign WHEN 'remove' THEN auth.may_remove WHEN 'grant' THEN auth.may_grant ELSE false END AND (auth.key_id IS NULL OR auth.key_id=k.id)
          AND ((auth.holder_kind='user' AND auth.holder_id=a.id)
            OR (auth.holder_kind='group' AND auth.holder_id IN (SELECT id FROM groups))
            OR (auth.holder_kind='role' AND auth.holder_id IN (SELECT id FROM roles))))
$fn$;
REVOKE ALL ON FUNCTION lodge_private.key_action_authorized(uuid,uuid,uuid,text) FROM PUBLIC;
CREATE OR REPLACE FUNCTION lodge_private.sealed_remove_authorized(p_project uuid,p_key uuid,p_actor uuid)
RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT lodge_private.key_action_authorized(p_project,p_key,p_actor,'remove')
$fn$;
