CREATE FUNCTION lodge_private.marking_holder_valid(p_project uuid,p_kind text,p_holder uuid)
RETURNS boolean LANGUAGE sql STABLE SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT EXISTS(SELECT 1 FROM public.projects p WHERE p.id=p_project AND (
        (p_kind='user' AND EXISTS(SELECT 1 FROM public.users u WHERE u.id=p_holder
            AND (u.tenant_id IS NOT DISTINCT FROM p.tenant_id OR (u.is_admin AND u.tenant_id IS NULL))))
        OR (p_kind='group' AND EXISTS(SELECT 1 FROM public.groups g WHERE g.id=p_holder AND g.tenant_id IS NOT DISTINCT FROM p.tenant_id))
        OR (p_kind='role' AND EXISTS(SELECT 1 FROM public.role_definitions r WHERE r.id=p_holder
            AND (r.tenant_id IS NULL OR r.tenant_id IS NOT DISTINCT FROM p.tenant_id)
            AND (r.project_id IS NULL OR r.project_id=p.id)))))
$fn$;
REVOKE ALL ON FUNCTION lodge_private.marking_holder_valid(uuid,text,uuid) FROM PUBLIC;

CREATE FUNCTION lodge_private.set_marking_clearance(p_project uuid,p_key uuid,p_actor uuid,p_args jsonb)
RETURNS jsonb LANGUAGE plpgsql SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE holder uuid:=(p_args->>'holder_id')::uuid; recipient_kind text:=p_args->>'holder_kind';
    is_enabled boolean:=(p_args->>'enabled')::boolean; selector jsonb; rule uuid; tenant uuid; version integer; job uuid;
    managed text:='marking-clearance:'||p_key::text||':'||recipient_kind||':'||holder::text;
BEGIN
    PERFORM pg_advisory_xact_lock(hashtextextended(p_project::text,1963));
    IF NOT lodge_private.key_action_authorized(p_project,p_key,p_actor,'grant')
       OR NOT lodge_private.marking_holder_valid(p_project,recipient_kind,holder) OR is_enabled IS NULL THEN
        RAISE EXCEPTION 'Current clearance authority and a valid recipient are required' USING ERRCODE='42501';
    END IF;
    IF length(coalesce(p_args->>'justification',''))>4000 THEN
        RAISE EXCEPTION 'Clearance justification is too long' USING ERRCODE='22023';
    END IF;
    SELECT tenant_id INTO tenant FROM public.projects WHERE id=p_project;
    SELECT id INTO rule FROM public.access_rules WHERE project_id=p_project AND managed_for=managed FOR UPDATE;
    IF rule IS NULL AND NOT is_enabled THEN RETURN jsonb_build_object('changed',false,'enabled',false); END IF;
    selector:=CASE recipient_kind WHEN 'user' THEN jsonb_build_object('source','direct','principal_kind','user','principal_id',holder)
        ELSE jsonb_build_object('source',recipient_kind,'selector_id',holder) END;
    INSERT INTO public.access_rules(id,tenant_id,project_id,kind,name,definition,managed_for,enabled,created_by,updated_by,applied_version)
    VALUES(coalesce(rule,gen_random_uuid()),tenant,p_project,'grant','Clearance / '||p_key::text||' / '||recipient_kind||' / '||holder::text,
        jsonb_build_object('kind','grant','selector',selector,'scopes','[]'::jsonb,'clearances',jsonb_build_array(p_key)),
        managed,is_enabled,p_actor,p_actor,0)
    ON CONFLICT(project_id,managed_for) DO UPDATE SET enabled=EXCLUDED.enabled,
        version=access_rules.version+1,applied_version=0,updated_by=p_actor,updated_at=clock_timestamp()
    RETURNING id,access_rules.version INTO rule,version;
    -- Revoke only this decision's materialization; independent rules survive.
    DELETE FROM public.access_principal_grants WHERE project_id=p_project AND source_id=rule;
    UPDATE public.access_work SET status=CASE WHEN status='queued' THEN 'cancelled' ELSE 'cancelling' END,
        finished_at=CASE WHEN status='queued' THEN clock_timestamp() ELSE finished_at END
    WHERE rule_id=rule AND project_id=p_project AND kind='rule_apply' AND status IN ('queued','running');
    INSERT INTO public.access_work(tenant_id,project_id,kind,rule_id,payload,requested_by)
    VALUES(tenant,p_project,'rule_apply',rule,jsonb_build_object('rule_kind','grant'),p_actor) RETURNING id INTO job;
    RETURN jsonb_build_object('changed',true,'id',rule,'enabled',is_enabled,'version',version,'work_id',job);

END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.set_marking_clearance(uuid,uuid,uuid,jsonb) FROM PUBLIC;
