-- Metadata receivers expose only keys for which the authenticated person has
-- a current appointment. They never issue a project-wide policy read receipt.
CREATE FUNCTION lodge_private.marking_operator_key(p_project uuid,p_key uuid,p_actor uuid)
RETURNS jsonb LANGUAGE sql STABLE SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT jsonb_build_object('id',k.id,'project_id',p.id,'project_name',p.name,
        'dimension_id',k.dimension_id,'value',k.value,'name',k.name,'sealed',k.sealed,
        'default_operations',k.default_operations,'caller',jsonb_build_object(
            'may_grant',lodge_private.key_action_authorized(p.id,k.id,p_actor,'grant'),
            'may_assign',lodge_private.key_action_authorized(p.id,k.id,p_actor,'assign'),
            'may_remove',lodge_private.key_action_authorized(p.id,k.id,p_actor,'remove')))
    FROM public.access_keys k JOIN public.access_dimensions d ON d.id=k.dimension_id
        JOIN public.projects p ON p.id=k.project_id
    WHERE k.id=p_key AND p.id=p_project AND d.kind='marking' AND d.key<>'lodge_system'
$fn$;
REVOKE ALL ON FUNCTION lodge_private.marking_operator_key(uuid,uuid,uuid) FROM PUBLIC;

CREATE FUNCTION lodge_private.marking_assignment_metadata(p_id uuid)
RETURNS jsonb LANGUAGE sql STABLE SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT jsonb_build_object('id',a.id,'key_id',a.key_id,'project_id',a.project_id,
        'target_kind',a.target_kind,'target_id',a.target_id,'property_name',nullif(a.property_name,''),
        'operations',a.operations,'sealed',k.sealed,'assigned_by',a.assigned_by,'created_at',a.created_at)
    FROM lodge_private.steward_markings a JOIN public.access_keys k ON k.id=a.key_id WHERE a.id=p_id
$fn$;
REVOKE ALL ON FUNCTION lodge_private.marking_assignment_metadata(uuid) FROM PUBLIC;

CREATE FUNCTION lodge_private.scoped_sealed_metadata(p_project uuid,p_key uuid,p_floor uuid DEFAULT NULL)
RETURNS SETOF jsonb LANGUAGE sql STABLE SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT jsonb_build_object('id',s.id,'target_kind',s.target_kind,'target_id',s.target_id,
        'property_name',s.property_name,'operation',s.operation,'key_id',s.key_id,'version',s.version,
        'evidence_digest',lodge_private.sealed_requirement_digest(s.id),'work_id',s.removal_work_id,
        'approvals',coalesce((SELECT jsonb_agg(jsonb_build_object('approval_id',a.id,'actor_id',a.actor_id,
            'display_name',u.display_name,'approved_at',a.approved_at,'reason',a.reason,
            'current',lodge_private.sealed_remove_authorized(p_project,s.key_id,a.actor_id)) ORDER BY a.approved_at)
            FROM lodge_private.sealed_removal_approvals a LEFT JOIN public.users u ON u.id=a.actor_id
            WHERE a.floor_id=s.id AND a.version=s.version AND a.withdrawn_at IS NULL
                AND a.evidence_digest=lodge_private.sealed_requirement_digest(s.id)),'[]'::jsonb))
    FROM lodge_private.sealed_requirements s WHERE s.project_id=p_project AND s.key_id=p_key
        AND s.removed_at IS NULL AND (p_floor IS NULL OR s.id=p_floor)
$fn$;
REVOKE ALL ON FUNCTION lodge_private.scoped_sealed_metadata(uuid,uuid,uuid) FROM PUBLIC;

CREATE FUNCTION lodge_private.read_marking_operator(p_project uuid,p_key uuid,p_actor uuid,p_action text,p_args jsonb)
RETURNS jsonb LANGUAGE plpgsql SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE page_size integer:=coalesce((p_args->>'limit')::integer,100);
    start_at integer:=coalesce((p_args->>'offset')::integer,0); items jsonb; total bigint;
BEGIN
    IF page_size NOT BETWEEN 1 AND 100 OR start_at<0 THEN
        RAISE EXCEPTION 'Invalid marking page' USING ERRCODE='22023';
    END IF;
    IF p_action='assignments' THEN
        SELECT count(*) INTO total FROM lodge_private.steward_markings
        WHERE project_id=p_project AND key_id=p_key AND removed_at IS NULL;
        SELECT coalesce(jsonb_agg(lodge_private.marking_assignment_metadata(a.id) ORDER BY a.id),'[]'::jsonb)
        INTO items FROM (SELECT id FROM lodge_private.steward_markings WHERE project_id=p_project
            AND key_id=p_key AND removed_at IS NULL ORDER BY id LIMIT page_size OFFSET start_at) a;
    ELSIF p_action='clearances' THEN
        SELECT count(*) INTO total FROM public.access_rules WHERE project_id=p_project AND kind='grant'
            AND (definition->'clearances') ? p_key::text;
        SELECT coalesce(jsonb_agg(jsonb_build_object('id',r.id,
            'name',CASE WHEN r.managed THEN coalesce(nullif(btrim(u.display_name),''),u.email,g.name,d.name,'Unavailable recipient')
                ELSE 'Access rule' END,'enabled',r.enabled,
            'holder_name',CASE WHEN r.managed THEN coalesce(nullif(btrim(u.display_name),''),u.email,g.name,d.name,'Unavailable recipient') END,
            'holder_kind',CASE WHEN r.managed THEN CASE WHEN r.selector->>'source'='direct' THEN 'user' ELSE r.selector->>'source' END END,
            'holder_id',CASE WHEN r.managed THEN coalesce(u.id,g.id,d.id) END,
            'selector',CASE WHEN r.managed THEN r.selector END,'managed',r.managed,
            'version',r.version,'applied_version',r.applied_version) ORDER BY r.id),'[]'::jsonb)
        INTO items FROM (SELECT id,enabled,version,applied_version,definition->'selector' AS selector,
            coalesce(managed_for LIKE 'marking-clearance:'||p_key::text||':%',false) AS managed
            FROM public.access_rules WHERE project_id=p_project AND kind='grant'
                AND (definition->'clearances') ? p_key::text ORDER BY id LIMIT page_size OFFSET start_at) r
        JOIN public.projects p ON p.id=p_project
        LEFT JOIN public.users u ON r.managed AND r.selector->>'source'='direct'
            AND r.selector->>'principal_kind'='user' AND u.id::text=r.selector->>'principal_id'
            AND (u.tenant_id IS NOT DISTINCT FROM p.tenant_id OR (u.is_admin AND u.tenant_id IS NULL))
        LEFT JOIN public.groups g ON r.managed AND r.selector->>'source'='group'
            AND g.id::text=r.selector->>'selector_id' AND g.tenant_id IS NOT DISTINCT FROM p.tenant_id
        LEFT JOIN public.role_definitions d ON r.managed AND r.selector->>'source'='role'
            AND d.id::text=r.selector->>'selector_id'
            AND (d.tenant_id IS NULL OR d.tenant_id IS NOT DISTINCT FROM p.tenant_id)
            AND (d.project_id IS NULL OR d.project_id=p_project);
    ELSIF p_action='sealed.list' THEN
        SELECT count(*) INTO total FROM lodge_private.sealed_requirements
        WHERE project_id=p_project AND key_id=p_key AND removed_at IS NULL;
        SELECT coalesce(jsonb_agg(v ORDER BY v->>'id'),'[]'::jsonb) INTO items FROM (
            SELECT v FROM lodge_private.scoped_sealed_metadata(p_project,p_key) v
            ORDER BY v->>'id' LIMIT page_size OFFSET start_at) page;
    ELSE RAISE EXCEPTION 'Unsupported marking read' USING ERRCODE='22023'; END IF;
    RETURN jsonb_build_object('items',items,'total',total);
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.read_marking_operator(uuid,uuid,uuid,text,jsonb) FROM PUBLIC;

CREATE FUNCTION lodge_private.marking_operator_principals(p_project uuid,p_key uuid,p_actor uuid,p_args jsonb)
RETURNS jsonb LANGUAGE plpgsql SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE tenant uuid; kind text:=p_args->>'holder_kind'; query text:=coalesce(p_args->>'query','');
    page_size integer:=coalesce((p_args->>'limit')::integer,100); start_at integer:=coalesce((p_args->>'offset')::integer,0);
    total bigint; items jsonb;
BEGIN
    SELECT tenant_id INTO tenant FROM public.projects WHERE id=p_project;
    IF NOT (lodge_private.key_action_authorized(p_project,p_key,p_actor,'grant')
        OR lodge_private.marking_configuration_allowed(tenant,p_actor,'marking.authority.manage')) THEN
        RAISE EXCEPTION 'Current clearance or appointment authority is required' USING ERRCODE='42501';
    END IF;
    IF kind NOT IN ('user','group','role') OR kind IS NULL OR length(query)>200
        OR page_size NOT BETWEEN 1 AND 100 OR start_at<0 THEN
        RAISE EXCEPTION 'Invalid principal selection' USING ERRCODE='22023';
    END IF;
    WITH candidates AS (
        SELECT u.id,u.display_name AS name,u.email AS email FROM public.users u WHERE kind='user'
            AND u.is_active AND u.tenant_id IS NOT DISTINCT FROM tenant
        UNION ALL SELECT g.id,g.name,NULL FROM public.groups g WHERE kind='group' AND g.tenant_id IS NOT DISTINCT FROM tenant
        UNION ALL SELECT r.id,r.name,NULL FROM public.role_definitions r WHERE kind='role'
            AND (r.tenant_id IS NULL OR r.tenant_id IS NOT DISTINCT FROM tenant) AND (r.project_id IS NULL OR r.project_id=p_project)
    ) SELECT count(*) INTO total FROM candidates WHERE position(lower(query) IN lower(name))>0 OR position(lower(query) IN lower(email))>0;
    WITH candidates AS (
        SELECT u.id,u.display_name AS name,u.email AS email FROM public.users u WHERE kind='user'
            AND u.is_active AND u.tenant_id IS NOT DISTINCT FROM tenant
        UNION ALL SELECT g.id,g.name,NULL FROM public.groups g WHERE kind='group' AND g.tenant_id IS NOT DISTINCT FROM tenant
        UNION ALL SELECT r.id,r.name,NULL FROM public.role_definitions r WHERE kind='role'
            AND (r.tenant_id IS NULL OR r.tenant_id IS NOT DISTINCT FROM tenant) AND (r.project_id IS NULL OR r.project_id=p_project)
    ) SELECT coalesce(jsonb_agg(to_jsonb(c) ORDER BY c.name,c.id),'[]'::jsonb) INTO items FROM (
        SELECT * FROM candidates WHERE position(lower(query) IN lower(name))>0 OR position(lower(query) IN lower(email))>0
        ORDER BY name,id LIMIT page_size OFFSET start_at) c;
    RETURN jsonb_build_object('items',items,'total',total);
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.marking_operator_principals(uuid,uuid,uuid,jsonb) FROM PUBLIC;
