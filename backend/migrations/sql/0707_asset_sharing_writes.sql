ALTER TABLE public.access_work DROP CONSTRAINT access_work_kind_check;
ALTER TABLE public.access_work ADD CONSTRAINT access_work_kind_check CHECK(kind IN (
    'record','principal','rule_apply','rule_remove','rule_preview','check_access','input_approve','sharing_apply','source_propagate'));

CREATE FUNCTION lodge_private.sharing_principal_current(p_project uuid,p_kind text,p_id uuid)
RETURNS boolean LANGUAGE plpgsql STABLE SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE tenant uuid; admitted boolean;
BEGIN
    SELECT tenant_id INTO tenant FROM public.projects WHERE id=p_project;
    IF p_kind='guest' THEN
        IF to_regclass('public.guests') IS NULL THEN RETURN false; END IF;
        EXECUTE 'SELECT EXISTS(SELECT 1 FROM public.guests WHERE id=$1 AND tenant_id IS NOT DISTINCT FROM $2 AND status=''active'')'
          INTO admitted USING p_id,tenant;
        RETURN admitted;
    END IF;
    RETURN CASE p_kind
      WHEN 'user' THEN EXISTS(SELECT 1 FROM public.users u WHERE u.id=p_id AND u.is_active
        AND (u.tenant_id IS NOT DISTINCT FROM tenant OR (u.tenant_id IS NULL AND u.is_admin)))
      WHEN 'group' THEN EXISTS(SELECT 1 FROM public.groups g WHERE g.id=p_id
        AND g.tenant_id IS NOT DISTINCT FROM tenant)
      WHEN 'role' THEN EXISTS(SELECT 1 FROM public.role_definitions r WHERE r.id=p_id
        AND (r.tenant_id IS NULL OR r.tenant_id IS NOT DISTINCT FROM tenant)
        AND (r.project_id IS NULL OR r.project_id=p_project))
      WHEN 'service_account' THEN EXISTS(SELECT 1 FROM public.service_accounts a WHERE a.id=p_id
        AND a.tenant_id IS NOT DISTINCT FROM tenant AND a.deactivated_at IS NULL)
      ELSE false END;
END
$fn$;

CREATE FUNCTION lodge_update_asset_sharing(p_project uuid,p_kind text,p_asset uuid,p_revision text,
    p_restricted boolean,p_recipients jsonb) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE source record; recipient jsonb; tenant uuid; requirement uuid; rule uuid; job uuid;
    actor uuid:=nullif(current_setting('lodge.principal_id',true),'')::uuid; selector jsonb;
    arguments text:=encode(public.digest(jsonb_build_object('restricted',p_restricted,
        'recipients',p_recipients)::text,'sha256'),'hex'); current_rule record;
BEGIN
    PERFORM pg_advisory_xact_lock(hashtextextended(p_project::text,1963));
    PERFORM lodge_private.sharing_admit(p_project,p_kind,p_asset,'sharing.write',
        p_kind||':'||p_asset::text||':'||p_revision||':'||arguments);
    IF jsonb_typeof(p_recipients) IS DISTINCT FROM 'array' OR jsonb_array_length(p_recipients)>500
      OR p_restricted IS NULL OR (NOT p_restricted AND jsonb_array_length(p_recipients)>0) THEN
        RAISE EXCEPTION 'Choose at most 500 recipients for a restricted share' USING ERRCODE='23514';
    END IF;
    IF p_revision IS DISTINCT FROM lodge_private.sharing_revision(p_project,p_kind,p_asset) THEN
        RAISE EXCEPTION 'Sharing changed; reload before saving' USING ERRCODE='23514';
    END IF;
    FOR recipient IN SELECT value FROM jsonb_array_elements(p_recipients) LOOP
        IF jsonb_typeof(recipient) IS DISTINCT FROM 'object'
          OR (SELECT count(*) FROM jsonb_object_keys(recipient))<>2
          OR NOT recipient ?& ARRAY['principal_kind','principal_id']
          OR NOT coalesce(lodge_private.sharing_principal_current(p_project,
            recipient->>'principal_kind',(recipient->>'principal_id')::uuid),false) THEN
            RAISE EXCEPTION 'Recipient is not active in this project organization' USING ERRCODE='42501';
        END IF;
    END LOOP;
    SELECT * INTO source FROM lodge_private.sharing_source(p_project,p_kind,p_asset);
    SELECT tenant_id INTO tenant FROM public.projects WHERE id=p_project;
    IF source.dimension_id IS NULL AND NOT p_restricted THEN
        RETURN lodge_private.sharing_state(p_project,p_kind,p_asset);
    END IF;
    IF source.dimension_id IS NULL THEN
        source.dimension_id:=gen_random_uuid(); source.key_id:=gen_random_uuid();
        INSERT INTO public.access_dimensions(id,tenant_id,project_id,kind,key,name)
        VALUES(source.dimension_id,tenant,p_project,'scope','sharing_'||replace(source.source_id::text,'-',''),
            'Shared recipients');
        INSERT INTO public.access_keys(id,tenant_id,project_id,dimension_id,value,name)
        VALUES(source.key_id,tenant,p_project,source.dimension_id,'admitted','Shared recipient');
    END IF;
    IF EXISTS(SELECT 1 FROM public.access_requirement_contributions c
      JOIN public.access_tuples t ON t.id=c.tuple_id
      WHERE c.project_id=p_project AND c.target_kind=p_kind AND c.target_id=source.logical_id
        AND c.source_kind='direct' AND c.source_id=source.source_id
        AND (t.markings<>'{}'::uuid[] OR t.scope_requirements IS DISTINCT FROM
          jsonb_build_array(jsonb_build_object('dimension_id',source.dimension_id,
            'acceptable_keys',jsonb_build_array(source.key_id))))) THEN
        RAISE EXCEPTION 'The sharing source contains another requirement; review it first' USING ERRCODE='23514';
    END IF;
    FOR current_rule IN SELECT * FROM lodge_private.sharing_rules(p_project,source.source_id) LOOP
        IF jsonb_array_length(current_rule.definition->'scopes') IS DISTINCT FROM 1
          OR current_rule.definition#>>'{scopes,0,dimension_id}' IS DISTINCT FROM source.dimension_id::text
          OR current_rule.definition#>>'{scopes,0,values,source}' IS DISTINCT FROM 'constant'
          OR current_rule.definition#>'{scopes,0,values,values}' IS DISTINCT FROM '["admitted"]'::jsonb
          OR coalesce(current_rule.definition#>>'{scopes,0,whole_dimension}','false')<>'false'
          OR coalesce(current_rule.definition->'clearances','[]'::jsonb)<>'[]'::jsonb THEN
            RAISE EXCEPTION 'A managed sharing rule was changed; review its policy first' USING ERRCODE='23514';
        END IF;
        DELETE FROM public.access_principal_grants WHERE project_id=p_project AND source_id=current_rule.id;
        DELETE FROM public.access_rules WHERE project_id=p_project AND id=current_rule.id;
    END LOOP;
    UPDATE public.access_work SET status=CASE WHEN status='queued' THEN 'cancelled' ELSE 'cancelling' END,
        finished_at=CASE WHEN status='queued' THEN now() ELSE NULL END
    WHERE project_id=p_project AND kind='sharing_apply' AND payload->>'sharing_source'=source.source_id::text
        AND status IN ('queued','running');
    IF p_restricted THEN
        requirement:=public.lodge_intern_access_tuple(p_project,jsonb_build_array(jsonb_build_object(
            'dimension_id',source.dimension_id,'acceptable_keys',jsonb_build_array(source.key_id))),ARRAY[]::uuid[]);
        FOR recipient IN SELECT DISTINCT value FROM jsonb_array_elements(p_recipients) LOOP
            selector:=CASE WHEN recipient->>'principal_kind' IN ('user','service_account','guest') THEN jsonb_build_object(
              'source','direct','principal_kind',recipient->>'principal_kind','principal_id',recipient->>'principal_id')
              ELSE jsonb_build_object('source',recipient->>'principal_kind','selector_id',recipient->>'principal_id') END;
            rule:=gen_random_uuid();
            INSERT INTO public.access_rules(id,tenant_id,project_id,kind,name,definition,managed_for,created_by,updated_by)
            VALUES(rule,tenant,p_project,'grant','Shared with '||lodge_private.sharing_principal_label(p_project,
                recipient->>'principal_kind',(recipient->>'principal_id')::uuid),
              jsonb_build_object('kind','grant','selector',selector,'scopes',jsonb_build_array(jsonb_build_object(
                'dimension_id',source.dimension_id,'values',jsonb_build_object('source','constant',
                'values',jsonb_build_array('admitted')))),'clearances','[]'::jsonb),
              'sharing:'||source.source_id::text||':'||(recipient->>'principal_kind')||':'||(recipient->>'principal_id'),actor,actor);
        END LOOP;
    END IF;
    PERFORM public.lodge_set_access_contributions(p_project,'direct',source.source_id,jsonb_build_array(
        jsonb_build_object('target_kind',p_kind,'target_id',source.logical_id,'tuple_id',requirement)));
    IF p_restricted AND jsonb_array_length(p_recipients)>0 THEN
        job:=gen_random_uuid();
        INSERT INTO public.access_work(id,tenant_id,project_id,kind,payload,requested_by)
        VALUES(job,tenant,p_project,'sharing_apply',jsonb_build_object('sharing_source',source.source_id,
            'asset_kind',p_kind,'asset_id',p_asset,
            'sharing_revision',lodge_private.sharing_revision(p_project,p_kind,p_asset)),actor);
    END IF;
    INSERT INTO lodge_private.access_sharing_decisions(project_id,source_id,target_kind,target_id,
        actor_id,previous_revision,decision)
    VALUES(p_project,source.source_id,p_kind,source.logical_id,actor,p_revision,
        lodge_private.sharing_state(p_project,p_kind,p_asset));
    RETURN lodge_private.sharing_state(p_project,p_kind,p_asset);
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.sharing_principal_current(uuid,text,uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_update_asset_sharing(uuid,text,uuid,text,boolean,jsonb) FROM PUBLIC;
