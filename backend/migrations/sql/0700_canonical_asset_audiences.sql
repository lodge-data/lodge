-- Original decisions remain complete, private audit evidence after the old
-- enforcement tables are retired. New reads use only the canonical tuple model.
SET LOCAL TIME ZONE 'UTC';
CREATE TABLE lodge_private.access_retirement_sources (
    project_id uuid NOT NULL REFERENCES public.projects(id) ON DELETE CASCADE,
    policy_id uuid NOT NULL,
    source_kind text NOT NULL,
    source_id uuid NOT NULL,
    source_snapshot jsonb NOT NULL,
    dimension_id uuid NOT NULL,
    key_id uuid NOT NULL,
    rule_id uuid,
    migrated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(project_id,policy_id,source_kind,source_id)
);
ALTER TABLE lodge_private.access_retirement_sources ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON lodge_private.access_retirement_sources FROM PUBLIC;

-- This installer exists only inside the migration transaction and is dropped
-- below. No runtime caller can use migration ownership to grant a key.
CREATE FUNCTION lodge_private.migrate_audience_grant(p_project uuid,p_policy uuid,p_dimension uuid,p_key uuid,
    p_source_kind text,p_source uuid,p_kind text,p_principal uuid,p_snapshot jsonb)
RETURNS void LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE rule uuid:=gen_random_uuid(); tenant uuid; selector jsonb; recipient uuid;
BEGIN
    SELECT tenant_id INTO tenant FROM public.projects WHERE id=p_project;
    selector:=CASE p_kind WHEN 'user' THEN jsonb_build_object('source','direct','principal_kind','user','principal_id',p_principal)
        WHEN 'group' THEN jsonb_build_object('source','group','selector_id',p_principal)
        WHEN 'role' THEN jsonb_build_object('source','role','selector_id',p_principal) ELSE NULL END;
    IF selector IS NULL THEN RAISE EXCEPTION 'Unsupported saved audience principal' USING ERRCODE='23514'; END IF;
    INSERT INTO public.access_rules(id,tenant_id,project_id,kind,name,definition,managed_for,applied_version)
    VALUES(rule,tenant,p_project,'grant','Imported audience / '||p_policy::text||' / '||p_source_kind||' / '||p_source::text,
        jsonb_build_object('kind','grant','selector',selector,'scopes',jsonb_build_array(jsonb_build_object(
            'dimension_id',p_dimension,'values',jsonb_build_object('source','constant','values',jsonb_build_array('admitted')))),
            'clearances','[]'::jsonb),
        'audience:'||p_policy::text||':'||p_source_kind||':'||p_source::text,1);
    INSERT INTO lodge_private.access_retirement_sources(project_id,policy_id,source_kind,source_id,
        source_snapshot,dimension_id,key_id,rule_id)
    VALUES(p_project,p_policy,p_source_kind,p_source,p_snapshot,p_dimension,p_key,rule);
    FOR recipient IN
        WITH active AS (
            SELECT u.id FROM public.users u WHERE u.is_active
                AND (u.tenant_id IS NOT DISTINCT FROM tenant OR u.is_admin)
        ), groups AS (
            SELECT gm.user_id,gm.group_id FROM public.group_members gm JOIN public.groups g ON g.id=gm.group_id
                JOIN active u ON u.id=gm.user_id WHERE g.tenant_id IS NOT DISTINCT FROM tenant
                    AND (gm.tenant_id IS NULL OR gm.tenant_id IS NOT DISTINCT FROM tenant)
        ), roles AS (
            SELECT m.user_id,m.role_id FROM public.project_members m JOIN active u ON u.id=m.user_id WHERE m.project_id=p_project
            UNION SELECT g.user_id,m.role_id FROM public.project_group_members m JOIN groups g ON g.group_id=m.group_id
                WHERE m.project_id=p_project
            UNION SELECT u.id,m.role_id FROM public.tenant_role_grants m JOIN active u ON u.id=m.user_id
                WHERE m.tenant_id IS NOT DISTINCT FROM tenant
            UNION SELECT g.user_id,m.role_id FROM public.tenant_role_grants m JOIN groups g ON g.group_id=m.group_id
                WHERE m.tenant_id IS NOT DISTINCT FROM tenant
        )
        SELECT u.id FROM active u WHERE (p_kind='user' AND u.id=p_principal)
            OR (p_kind='group' AND EXISTS(SELECT 1 FROM groups g WHERE g.user_id=u.id AND g.group_id=p_principal))
            OR (p_kind='role' AND EXISTS(SELECT 1 FROM roles held JOIN public.role_definitions r ON r.id=held.role_id
                WHERE held.user_id=u.id AND r.id=p_principal AND (r.project_id IS NULL OR r.project_id=p_project)
                    AND (r.tenant_id IS NULL OR r.tenant_id IS NOT DISTINCT FROM tenant)))
    LOOP
        INSERT INTO public.access_principal_grants(tenant_id,project_id,principal_kind,principal_id,key_id,source_kind,source_id)
        VALUES(tenant,p_project,'user',recipient::text,p_key,
            CASE p_kind WHEN 'role' THEN 'role' WHEN 'group' THEN 'group' ELSE 'direct' END,rule);
    END LOOP;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.migrate_audience_grant(uuid,uuid,uuid,uuid,text,uuid,text,uuid,jsonb) FROM PUBLIC;

DO $convert$
DECLARE policy record; grant_row record; bypass record; dimension uuid; key uuid; requirement uuid;
    source_table text; source_project uuid; source_tenant uuid; source_own uuid; project_tenant uuid; logical_id uuid;
BEGIN
    LOCK TABLE public.asset_audience_policies,public.asset_audience_grants IN SHARE MODE;
    FOR policy IN SELECT * FROM public.asset_audience_policies ORDER BY project_id,id LOOP
        PERFORM pg_advisory_xact_lock(hashtextextended(policy.project_id::text,1963));
        SELECT tenant_id INTO project_tenant FROM public.projects WHERE id=policy.project_id;
        IF policy.tenant_id IS DISTINCT FROM project_tenant THEN
            RAISE EXCEPTION 'Saved audience has inconsistent project ownership' USING ERRCODE='23514';
        END IF;
        source_table:=lodge_private.access_asset_table(policy.asset_kind);
        IF source_table IS NULL THEN RAISE EXCEPTION 'Unsupported saved audience asset' USING ERRCODE='23514'; END IF;
        EXECUTE format('SELECT project_id,tenant_id,own_access_tuple_id FROM public.%I WHERE id=$1',source_table)
            INTO source_project,source_tenant,source_own USING policy.asset_id;
        IF source_project IS NOT NULL AND (source_project IS DISTINCT FROM policy.project_id
            OR (source_tenant IS NOT NULL AND source_tenant IS DISTINCT FROM project_tenant)) THEN
            RAISE EXCEPTION 'Saved audience target has inconsistent project ownership' USING ERRCODE='23514';
        END IF;
        dimension:=gen_random_uuid(); key:=gen_random_uuid();
        INSERT INTO public.access_dimensions(id,tenant_id,project_id,kind,key,name)
        VALUES(dimension,project_tenant,policy.project_id,'scope','audience_'||replace(policy.id::text,'-',''),
            'Asset audience '||policy.id::text);
        INSERT INTO public.access_keys(id,tenant_id,project_id,dimension_id,value,name)
        VALUES(key,project_tenant,policy.project_id,dimension,'admitted','Admitted');
        requirement:=public.lodge_intern_access_tuple(policy.project_id,jsonb_build_array(jsonb_build_object(
            'dimension_id',dimension,'acceptable_keys',jsonb_build_array(key))),ARRAY[]::uuid[]);
        logical_id:=lodge_private.logical_access_target(policy.project_id,policy.asset_kind,policy.asset_id);
        -- Older trusted writers could set an own floor directly. Give that
        -- existing decision its own source before adding the audience source.
        IF source_own IS NOT NULL AND NOT EXISTS(SELECT 1 FROM public.access_requirement_contributions
            WHERE project_id=policy.project_id AND target_kind=policy.asset_kind AND target_id=logical_id) THEN
            PERFORM public.lodge_set_access_contributions(policy.project_id,'direct',logical_id,jsonb_build_array(jsonb_build_object(
                'target_kind',policy.asset_kind,'target_id',logical_id,'tuple_id',source_own)));
        END IF;
        PERFORM public.lodge_set_access_contributions(policy.project_id,'direct',policy.id,jsonb_build_array(jsonb_build_object(
            'target_kind',policy.asset_kind,'target_id',logical_id,'tuple_id',requirement)));
        INSERT INTO lodge_private.access_retirement_sources(project_id,policy_id,source_kind,source_id,
            source_snapshot,dimension_id,key_id)
        VALUES(policy.project_id,policy.id,'audience_policy',policy.id,to_jsonb(policy),dimension,key);
        FOR grant_row IN SELECT * FROM public.asset_audience_grants WHERE policy_id=policy.id ORDER BY id LOOP
            IF grant_row.tenant_id IS DISTINCT FROM project_tenant THEN
                RAISE EXCEPTION 'Saved audience grant has inconsistent tenant ownership' USING ERRCODE='23514';
            END IF;
            PERFORM lodge_private.migrate_audience_grant(policy.project_id,policy.id,dimension,key,
                'audience_grant',grant_row.id,grant_row.principal_kind,grant_row.principal_id,to_jsonb(grant_row));
        END LOOP;
        -- Preserve the existing bypass population as explicit ordinary grants.
        -- New administrators receive no implicit clearance under the new model.
        FOR bypass IN SELECT u.id,u.tenant_id,u.is_admin,(p.owner_id=u.id) AS project_owner
            FROM public.users u JOIN public.projects p ON p.id=policy.project_id
            WHERE u.is_active AND (u.is_admin OR u.id=p.owner_id)
        LOOP
            PERFORM lodge_private.migrate_audience_grant(policy.project_id,policy.id,dimension,key,
                'audience_bypass',bypass.id,'user',bypass.id,to_jsonb(bypass));
        END LOOP;
        -- Project administrators previously bypassed audiences. Their migrated
        -- rule is visible and revokes through ordinary current role membership.
        FOR bypass IN SELECT r.id,r.key,r.name FROM public.role_definitions r
            WHERE (r.tenant_id IS NULL OR r.tenant_id IS NOT DISTINCT FROM project_tenant)
                AND (r.project_id IS NULL OR r.project_id=policy.project_id)
                AND ((r.builtin AND r.key IN ('admin','tenant_admin'))
                    OR (NOT r.builtin AND r.capabilities::jsonb ? 'project.member.manage'))
        LOOP
            PERFORM lodge_private.migrate_audience_grant(policy.project_id,policy.id,dimension,key,
                'audience_admin_role',bypass.id,'role',bypass.id,to_jsonb(bypass));
        END LOOP;
    END LOOP;
END
$convert$;
DROP FUNCTION lodge_private.migrate_audience_grant(uuid,uuid,uuid,uuid,text,uuid,text,uuid,jsonb);
