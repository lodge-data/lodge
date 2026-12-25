-- Sharing is one independent canonical requirement source. Saved recipients are
-- ordinary grant rules; every other classification and inherited floor remains.
CREATE TABLE lodge_private.access_sharing_decisions(
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id uuid NOT NULL REFERENCES public.projects(id) ON DELETE CASCADE,
    source_id uuid NOT NULL,
    target_kind text NOT NULL,
    target_id uuid NOT NULL,
    actor_id uuid NOT NULL,
    previous_revision text NOT NULL,
    decision jsonb NOT NULL,
    recorded_at timestamptz NOT NULL DEFAULT now()
);
REVOKE ALL ON lodge_private.access_sharing_decisions FROM PUBLIC;
ALTER TABLE lodge_private.access_sharing_decisions ENABLE ROW LEVEL SECURITY;

CREATE FUNCTION lodge_private.sharing_source(p_project uuid,p_kind text,p_asset uuid)
RETURNS TABLE(source_id uuid,logical_id uuid,dimension_id uuid,key_id uuid)
LANGUAGE plpgsql STABLE SET search_path=pg_catalog,public,pg_temp AS $fn$
BEGIN
    logical_id:=lodge_private.logical_access_target(p_project,p_kind,p_asset);
    SELECT a.policy_id,a.dimension_id,a.key_id INTO source_id,dimension_id,key_id
    FROM lodge_private.access_retirement_sources a
    WHERE a.project_id=p_project AND a.source_kind='audience_policy'
      AND a.source_snapshot->>'asset_kind'=p_kind
      AND lodge_private.logical_access_target(p_project,p_kind,(a.source_snapshot->>'asset_id')::uuid)=logical_id
    ORDER BY a.policy_id LIMIT 1;
    IF source_id IS NULL THEN
        source_id:=substr(encode(public.digest(p_project::text||':'||p_kind||':'||logical_id::text,'sha256'),'hex'),1,32)::uuid;
        SELECT d.id,k.id INTO dimension_id,key_id FROM public.access_dimensions d
        JOIN public.access_keys k ON k.dimension_id=d.id AND k.value='admitted'
        WHERE d.project_id=p_project AND d.key='sharing_'||replace(source_id::text,'-','');
    END IF;
    RETURN NEXT;
END
$fn$;

CREATE FUNCTION lodge_private.sharing_rules(p_project uuid,p_source uuid)
RETURNS SETOF public.access_rules LANGUAGE sql STABLE
SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT r.* FROM public.access_rules r WHERE r.project_id=p_project AND r.kind='grant'
      AND (r.managed_for LIKE 'sharing:'||p_source::text||':%'
        OR r.managed_for LIKE 'audience:'||p_source::text||':%')
$fn$;

CREATE FUNCTION lodge_private.sharing_revision(p_project uuid,p_kind text,p_asset uuid)
RETURNS text LANGUAGE sql STABLE SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT encode(public.digest(jsonb_build_object('source',s.source_id,
      'requirement',(SELECT tuple_id FROM public.access_requirement_contributions c
        WHERE c.project_id=p_project AND c.target_kind=p_kind AND c.target_id=s.logical_id
          AND c.source_kind='direct' AND c.source_id=s.source_id),
      'rules',(SELECT coalesce(jsonb_agg(jsonb_build_object('id',r.id,'definition',r.definition,
        'version',r.version,'enabled',r.enabled) ORDER BY r.id),'[]'::jsonb)
        FROM lodge_private.sharing_rules(p_project,s.source_id) r))::text,'sha256'),'hex')
    FROM lodge_private.sharing_source(p_project,p_kind,p_asset) s
$fn$;

CREATE FUNCTION lodge_private.sharing_admit(p_project uuid,p_kind text,p_asset uuid,
    p_operation text,p_target text,p_content boolean DEFAULT true)
RETURNS void LANGUAGE plpgsql SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE asset record;
BEGIN
    SELECT * INTO asset FROM lodge_private.history_source_state(p_kind,p_asset);
    IF NOT FOUND OR asset.project_id IS DISTINCT FROM p_project
      OR NOT lodge_private.transfer_principal_current(p_project)
      OR current_setting('lodge.principal_kind',true) IS DISTINCT FROM 'user'
      OR NOT public.lodge_access_admin_write_allowed(p_project,p_operation,p_target)
      OR (p_content AND (NOT lodge_private.history_caller_can_read(p_project,asset.tenant_id,asset.requirement)
        OR EXISTS(SELECT 1 FROM public.lodge_denied_access_operations(p_project,p_kind,ARRAY[p_asset],'read')
            WHERE property_name=''))) THEN
        RAISE EXCEPTION 'Current exact asset sharing admission required' USING ERRCODE='42501';
    END IF;
END
$fn$;

CREATE FUNCTION lodge_private.sharing_principal_label(p_project uuid,p_kind text,p_id uuid)
RETURNS text LANGUAGE plpgsql STABLE SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE label text; tenant uuid;
BEGIN
    SELECT tenant_id INTO tenant FROM public.projects WHERE id=p_project;
    IF p_kind='user' THEN
        SELECT coalesce(nullif(display_name,''),email) INTO label FROM public.users
        WHERE id=p_id AND (tenant_id IS NOT DISTINCT FROM tenant OR is_admin);
    ELSIF p_kind='group' THEN
        SELECT name INTO label FROM public.groups WHERE id=p_id AND tenant_id IS NOT DISTINCT FROM tenant;
    ELSIF p_kind='role' THEN
        SELECT name INTO label FROM public.role_definitions WHERE id=p_id
          AND (tenant_id IS NULL OR tenant_id IS NOT DISTINCT FROM tenant)
          AND (project_id IS NULL OR project_id=p_project);
    ELSIF p_kind='service_account' THEN
        SELECT name INTO label FROM public.service_accounts WHERE id=p_id
          AND tenant_id IS NOT DISTINCT FROM tenant;
    ELSIF p_kind='guest' AND to_regclass('public.guests') IS NOT NULL THEN
        EXECUTE 'SELECT coalesce(nullif(display_name,''''),email) FROM public.guests WHERE id=$1 AND tenant_id IS NOT DISTINCT FROM $2'
            INTO label USING p_id,tenant;
    END IF;
    RETURN coalesce(label,'Former '||p_kind);
END
$fn$;

CREATE FUNCTION lodge_private.sharing_state(p_project uuid,p_kind text,p_asset uuid)
RETURNS jsonb LANGUAGE sql STABLE SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT jsonb_build_object('restricted',EXISTS(SELECT 1 FROM public.access_requirement_contributions c
        WHERE c.project_id=p_project AND c.target_kind=p_kind AND c.target_id=s.logical_id
          AND c.source_kind='direct' AND c.source_id=s.source_id),
      'revision',lodge_private.sharing_revision(p_project,p_kind,p_asset),
      'recipients',coalesce((SELECT jsonb_agg(jsonb_build_object('principal_kind',q.kind,
        'principal_id',q.id,'label',lodge_private.sharing_principal_label(p_project,q.kind,q.id))
        ORDER BY q.kind,q.id) FROM (
          SELECT DISTINCT CASE r.definition#>>'{selector,source}' WHEN 'direct'
              THEN r.definition#>>'{selector,principal_kind}' ELSE r.definition#>>'{selector,source}' END AS kind,
            coalesce(r.definition#>>'{selector,principal_id}',r.definition#>>'{selector,selector_id}')::uuid AS id
          FROM lodge_private.sharing_rules(p_project,s.source_id) r WHERE r.enabled
        ) q),'[]'::jsonb),
      'latest_job_id',(SELECT w.id FROM public.access_work w WHERE w.project_id=p_project
        AND w.kind='sharing_apply' AND w.payload->>'sharing_source'=s.source_id::text
        ORDER BY w.created_at DESC,w.id DESC LIMIT 1))
    FROM lodge_private.sharing_source(p_project,p_kind,p_asset) s
$fn$;

CREATE FUNCTION lodge_asset_sharing(p_project uuid,p_kind text,p_asset uuid)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
BEGIN
    PERFORM lodge_private.sharing_admit(p_project,p_kind,p_asset,'sharing.read',p_kind||':'||p_asset::text);
    RETURN lodge_private.sharing_state(p_project,p_kind,p_asset);
END
$fn$;

REVOKE ALL ON FUNCTION lodge_private.sharing_source(uuid,text,uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.sharing_rules(uuid,uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.sharing_revision(uuid,text,uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.sharing_admit(uuid,text,uuid,text,text,boolean) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.sharing_principal_label(uuid,text,uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.sharing_state(uuid,text,uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_asset_sharing(uuid,text,uuid) FROM PUBLIC;
