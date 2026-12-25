CREATE FUNCTION lodge_operate_marking(p_payload text,p_signature text)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE receipt jsonb; actor uuid; tenant uuid; project uuid; operated_key uuid; args jsonb; action text;
    ambient_tenant uuid:=nullif(current_setting('lodge.tenant_id',true),'')::uuid;
    person public.users%ROWTYPE; result jsonb; items jsonb; total bigint; page_size integer; start_at integer;
BEGIN
    receipt:=lodge_private.verify_auth_assertion(p_payload,p_signature,'lodge-db:marking-operator');
    actor:=(receipt->>'actor')::uuid; tenant:=(receipt->>'tenant')::uuid;
    project:=(receipt->>'project')::uuid; operated_key:=(receipt->>'key')::uuid;
    action:=receipt->>'action'; args:=receipt->'arguments';
    SELECT * INTO person FROM public.users WHERE id=actor AND is_active;
    IF NOT FOUND OR current_setting('lodge.principal_kind',true) IS DISTINCT FROM 'user'
        OR actor::text IS DISTINCT FROM current_setting('lodge.principal_id',true)
        OR receipt->>'transaction' IS DISTINCT FROM pg_current_xact_id()::text
        OR jsonb_typeof(args) IS DISTINCT FROM 'object'
        OR (person.tenant_id IS DISTINCT FROM tenant AND NOT (person.is_admin AND person.tenant_id IS NULL))
        OR (ambient_tenant IS DISTINCT FROM tenant AND NOT (person.is_admin AND person.tenant_id IS NULL AND ambient_tenant IS NULL)) THEN
        RAISE EXCEPTION 'Authenticated marking operator is required' USING ERRCODE='42501';
    END IF;
    IF action='projects' THEN
        IF NOT (lodge_private.marking_configuration_allowed(tenant,actor,'marking.vocabulary.read')
            OR lodge_private.marking_configuration_allowed(tenant,actor,'marking.vocabulary.write')
            OR lodge_private.marking_configuration_allowed(tenant,actor,'marking.authority.manage')) THEN
            RAISE EXCEPTION 'Current marking configuration capability is required' USING ERRCODE='42501';
        END IF;
        page_size:=coalesce((args->>'limit')::integer,100); start_at:=coalesce((args->>'offset')::integer,0);
        IF page_size NOT BETWEEN 1 AND 100 OR start_at<0 THEN RAISE EXCEPTION 'Invalid project page' USING ERRCODE='22023'; END IF;
        SELECT count(*) INTO total FROM public.projects p WHERE p.tenant_id IS NOT DISTINCT FROM tenant;
        SELECT coalesce(jsonb_agg(to_jsonb(p) ORDER BY p.name,p.id),'[]'::jsonb) INTO items FROM (
            SELECT p.id,p.name FROM public.projects p WHERE p.tenant_id IS NOT DISTINCT FROM tenant
            ORDER BY p.name,p.id LIMIT page_size OFFSET start_at) p;
        RETURN jsonb_build_object('projects',items,'total',total);
    END IF;
    IF action='approvals.mine' THEN
        page_size:=coalesce((args->>'limit')::integer,100); start_at:=coalesce((args->>'offset')::integer,0);
        IF page_size NOT BETWEEN 1 AND 100 OR start_at<0 THEN RAISE EXCEPTION 'Invalid approval page' USING ERRCODE='22023'; END IF;
        SELECT count(*) INTO total FROM lodge_private.sealed_removal_approvals a
            JOIN lodge_private.sealed_requirements s ON s.id=a.floor_id
            JOIN public.projects p ON p.id=s.project_id
            WHERE a.actor_id=actor AND a.withdrawn_at IS NULL AND s.removed_at IS NULL
                AND p.tenant_id IS NOT DISTINCT FROM tenant;
        SELECT coalesce(jsonb_agg(q.value ORDER BY q.approved_at DESC,q.id),'[]'::jsonb) INTO items FROM (
            SELECT a.id,a.approved_at,jsonb_build_object('approval_id',a.id,'floor_id',a.floor_id,
                'project_id',s.project_id,'key_id',s.key_id,'version',a.version,'reason',a.reason,
                'approved_at',a.approved_at,'current',a.version=s.version
                    AND a.evidence_digest=lodge_private.sealed_requirement_digest(s.id)
                    AND lodge_private.key_action_authorized(s.project_id,s.key_id,actor,'remove')) AS value
            FROM lodge_private.sealed_removal_approvals a JOIN lodge_private.sealed_requirements s ON s.id=a.floor_id
                JOIN public.projects p ON p.id=s.project_id
            WHERE a.actor_id=actor AND a.withdrawn_at IS NULL AND s.removed_at IS NULL
                AND p.tenant_id IS NOT DISTINCT FROM tenant
            ORDER BY a.approved_at DESC,a.id LIMIT page_size OFFSET start_at) q;
        RETURN jsonb_build_object('items',items,'total',total);
    END IF;
    IF action='discover' THEN
        page_size:=coalesce((args->>'limit')::integer,100); start_at:=coalesce((args->>'offset')::integer,0);
        IF page_size NOT BETWEEN 1 AND 100 OR start_at<0 THEN RAISE EXCEPTION 'Invalid marking page' USING ERRCODE='22023'; END IF;
        WITH operated AS (
            SELECT k.id FROM public.access_keys k JOIN public.access_dimensions d ON d.id=k.dimension_id
            JOIN public.projects p ON p.id=k.project_id WHERE p.tenant_id IS NOT DISTINCT FROM tenant
                AND d.kind='marking' AND d.key<>'lodge_system' AND (
                    lodge_private.key_action_authorized(p.id,k.id,actor,'grant')
                    OR lodge_private.key_action_authorized(p.id,k.id,actor,'assign')
                    OR lodge_private.key_action_authorized(p.id,k.id,actor,'remove')))
        SELECT count(*) INTO total FROM operated;
        SELECT coalesce(jsonb_agg(lodge_private.marking_operator_key(q.project_id,q.id,actor) ORDER BY q.id),'[]'::jsonb)
        INTO items FROM (SELECT k.id,k.project_id FROM public.access_keys k JOIN public.access_dimensions d ON d.id=k.dimension_id
            JOIN public.projects p ON p.id=k.project_id WHERE p.tenant_id IS NOT DISTINCT FROM tenant
                AND d.kind='marking' AND d.key<>'lodge_system' AND (
                    lodge_private.key_action_authorized(p.id,k.id,actor,'grant')
                    OR lodge_private.key_action_authorized(p.id,k.id,actor,'assign')
                    OR lodge_private.key_action_authorized(p.id,k.id,actor,'remove'))
            ORDER BY k.id LIMIT page_size OFFSET start_at) q;
        RETURN jsonb_build_object('markings',items,'total',total);
    END IF;
    IF action LIKE 'vocabulary.%' OR action LIKE 'authority.%' THEN
        IF NOT EXISTS(SELECT 1 FROM public.projects p WHERE p.id=project AND p.tenant_id IS NOT DISTINCT FROM tenant) THEN
            RAISE EXCEPTION 'Marking project is unavailable' USING ERRCODE='42501';
        END IF;
        result:=lodge_private.configure_marking(project,operated_key,actor,action,args);
        IF action NOT IN ('vocabulary.list','authority.list') THEN
            INSERT INTO lodge_private.marking_operator_audit(project_id,actor_id,operation,decision)
            VALUES(project,actor,action,jsonb_build_object('key_id',operated_key,'arguments',args,'result',result));
        END IF;
        RETURN result;
    END IF;
    IF NOT EXISTS(SELECT 1 FROM public.projects p JOIN public.access_keys k ON k.project_id=p.id
        JOIN public.access_dimensions d ON d.id=k.dimension_id WHERE p.id=project AND k.id=operated_key
            AND p.tenant_id IS NOT DISTINCT FROM tenant AND d.kind='marking' AND d.key<>'lodge_system') THEN
        RAISE EXCEPTION 'Marking is unavailable' USING ERRCODE='42501';
    END IF;
    IF action='principals' THEN
        RETURN lodge_private.marking_operator_principals(project,operated_key,actor,args);
    END IF;
    IF action='sealed.withdraw' THEN
        result:=lodge_private.operate_marking_seal(project,operated_key,actor,action,args,receipt);
    ELSE
        IF NOT (lodge_private.key_action_authorized(project,operated_key,actor,'grant')
            OR lodge_private.key_action_authorized(project,operated_key,actor,'assign')
            OR lodge_private.key_action_authorized(project,operated_key,actor,'remove')) THEN
            RAISE EXCEPTION 'Current marking authority is required' USING ERRCODE='42501';
        END IF;
        IF action='assign' THEN result:=lodge_private.assign_steward_marking(project,operated_key,actor,args);
        ELSIF action='remove' THEN result:=lodge_private.remove_steward_marking(project,operated_key,actor,args);
        ELSIF action='clearance.set' THEN result:=lodge_private.set_marking_clearance(project,operated_key,actor,args);
        ELSIF action IN ('assignments','clearances','sealed.list') THEN
            IF (action='clearances' AND NOT lodge_private.key_action_authorized(project,operated_key,actor,'grant'))
                OR (action='sealed.list' AND NOT lodge_private.key_action_authorized(project,operated_key,actor,'remove')) THEN
                RAISE EXCEPTION 'Current marking authority is required' USING ERRCODE='42501';
            END IF;
            result:=lodge_private.read_marking_operator(project,operated_key,actor,action,args);
        ELSIF action='sealed.approve' THEN result:=lodge_private.operate_marking_seal(project,operated_key,actor,action,args,receipt);
        ELSIF action IN ('jobs','job','job.cancel','job.retry') THEN
            result:=lodge_private.operate_marking_work(project,operated_key,actor,action,args);
        ELSE RAISE EXCEPTION 'Unsupported marking action' USING ERRCODE='22023'; END IF;
    END IF;
    IF action NOT IN ('assignments','clearances','sealed.list','jobs','job') THEN
        INSERT INTO lodge_private.marking_operator_audit(project_id,actor_id,operation,decision)
        VALUES(project,actor,action,jsonb_build_object('key_id',operated_key,'arguments',args,'result',result));
    END IF;
    RETURN result;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_operate_marking(text,text) FROM PUBLIC;
DO $grants$ BEGIN IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='lodge_app') THEN
    GRANT EXECUTE ON FUNCTION lodge_operate_marking(text,text) TO lodge_app;
END IF; END $grants$;
