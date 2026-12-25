-- Defining the vocabulary and appointing its operators use the existing tenant
-- capabilities. They do not imply any clearance, ASSIGN, REMOVE or GRANT power.
CREATE FUNCTION lodge_private.marking_configuration_allowed(p_tenant uuid,p_actor uuid,p_capability text)
RETURNS boolean LANGUAGE sql STABLE SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT EXISTS(SELECT 1 FROM public.users u WHERE u.id=p_actor AND u.is_active AND (
        (u.is_admin AND u.tenant_id IS NULL) OR (u.tenant_id IS NOT DISTINCT FROM p_tenant AND EXISTS(
            SELECT 1 FROM public.tenant_role_grants t JOIN public.role_definitions r ON r.id=t.role_id
            WHERE t.tenant_id IS NOT DISTINCT FROM p_tenant AND r.tenant_id IS NOT DISTINCT FROM p_tenant
                AND r.project_id IS NULL AND (t.user_id=u.id OR EXISTS(
                    SELECT 1 FROM public.group_members gm JOIN public.groups g ON g.id=gm.group_id
                    WHERE gm.user_id=u.id AND g.id=t.group_id AND g.tenant_id IS NOT DISTINCT FROM p_tenant
                        AND (gm.tenant_id IS NULL OR gm.tenant_id IS NOT DISTINCT FROM p_tenant)))
                AND ((r.builtin AND r.key='tenant_admin' AND r.scope='tenant')
                    OR (NOT r.builtin AND r.capabilities::jsonb ? p_capability))))))
$fn$;
REVOKE ALL ON FUNCTION lodge_private.marking_configuration_allowed(uuid,uuid,text) FROM PUBLIC;

-- Appointing or removing marking authority needs the same authority the caller
-- delegates or withdraws; configuration capability is not a marking-authority
-- bypass. The only exception is appointing the first operator of a marking
-- that has no authority, no access tuple and no active seal.
CREATE FUNCTION lodge_private.marking_authority_change_allowed(p_project uuid,p_key uuid,p_dimension uuid,
    p_actor uuid,p_grant boolean,p_assign boolean,p_remove boolean)
RETURNS boolean LANGUAGE sql STABLE SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT ((NOT p_grant OR lodge_private.key_action_authorized(p_project,p_key,p_actor,'grant'))
            AND (NOT p_assign OR lodge_private.key_action_authorized(p_project,p_key,p_actor,'assign'))
            AND (NOT p_remove OR lodge_private.key_action_authorized(p_project,p_key,p_actor,'remove')))
        OR (NOT EXISTS(SELECT 1 FROM public.access_key_authorities a WHERE a.project_id=p_project
                AND a.dimension_id=p_dimension AND (a.key_id IS NULL OR a.key_id=p_key))
            AND NOT EXISTS(SELECT 1 FROM public.access_tuples t WHERE t.project_id=p_project
                AND (p_key=ANY(t.markings) OR position(p_key::text IN t.scope_requirements::text)>0))
            AND NOT EXISTS(SELECT 1 FROM lodge_private.sealed_requirements s WHERE s.key_id=p_key
                AND s.removed_at IS NULL))
$fn$;
REVOKE ALL ON FUNCTION lodge_private.marking_authority_change_allowed(uuid,uuid,uuid,uuid,boolean,boolean,boolean) FROM PUBLIC;

CREATE FUNCTION lodge_private.configure_marking(p_project uuid,p_key uuid,p_actor uuid,p_action text,p_args jsonb)
RETURNS jsonb LANGUAGE plpgsql SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE tenant uuid; dimension uuid; identifier uuid; operations text[];
    value text:=lower(btrim(p_args->>'value')); label text:=btrim(p_args->>'name');
    recipient_kind text:=p_args->>'holder_kind'; holder uuid:=(p_args->>'holder_id')::uuid;
    page_size integer:=coalesce((p_args->>'limit')::integer,100); start_at integer:=coalesce((p_args->>'offset')::integer,0);
    items jsonb; total bigint; may_grant boolean:=coalesce((p_args->>'may_grant')::boolean,false);
    may_assign boolean:=coalesce((p_args->>'may_assign')::boolean,false); may_remove boolean:=coalesce((p_args->>'may_remove')::boolean,false);
    required text; current_authority record;
BEGIN
    SELECT tenant_id INTO tenant FROM public.projects WHERE id=p_project;
    required:=CASE WHEN p_action LIKE 'authority.%' THEN 'marking.authority.manage'
        WHEN p_action='vocabulary.list' THEN 'marking.vocabulary.read' ELSE 'marking.vocabulary.write' END;
    IF NOT lodge_private.marking_configuration_allowed(tenant,p_actor,required) THEN
        RAISE EXCEPTION 'Current marking configuration capability is required' USING ERRCODE='42501';
    END IF;
    IF page_size NOT BETWEEN 1 AND 100 OR start_at<0 THEN RAISE EXCEPTION 'Invalid marking page' USING ERRCODE='22023'; END IF;
    IF p_action='vocabulary.list' THEN
        SELECT count(*) INTO total FROM public.access_keys k JOIN public.access_dimensions d ON d.id=k.dimension_id
            WHERE k.project_id=p_project AND d.kind='marking' AND d.key<>'lodge_system';
        SELECT coalesce(jsonb_agg(lodge_private.marking_operator_key(p_project,q.id,p_actor) ORDER BY q.id),'[]'::jsonb)
        INTO items FROM (SELECT k.id FROM public.access_keys k JOIN public.access_dimensions d ON d.id=k.dimension_id
            WHERE k.project_id=p_project AND d.kind='marking' AND d.key<>'lodge_system' ORDER BY k.id LIMIT page_size OFFSET start_at) q;
        RETURN jsonb_build_object('markings',items,'total',total);
    END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended(p_project::text,1963));
    IF p_action='vocabulary.create' THEN
        IF coalesce(value,'')='' OR length(value)>64 OR coalesce(label,'')='' OR length(label)>200 THEN
            RAISE EXCEPTION 'Choose a marking code and name' USING ERRCODE='22023';
        END IF;
        INSERT INTO public.access_dimensions(tenant_id,project_id,kind,key,name)
        VALUES(tenant,p_project,'marking','operator_markings','Markings') ON CONFLICT(project_id,key) DO NOTHING;
        SELECT id INTO dimension FROM public.access_dimensions WHERE project_id=p_project AND key='operator_markings' AND kind='marking';
        IF dimension IS NULL THEN RAISE EXCEPTION 'Marking vocabulary conflicts with an existing dimension' USING ERRCODE='23514'; END IF;
        IF p_args->'default_operations'='[]'::jsonb THEN
            RAISE EXCEPTION 'Choose supported marking operations' USING ERRCODE='22023';
        END IF;
        SELECT coalesce(array_agg(DISTINCT v ORDER BY v),ARRAY['read','write','export','embed','agent','aggregate']::text[])
        INTO operations FROM jsonb_array_elements_text(nullif(p_args->'default_operations','null'::jsonb)) v;
        IF cardinality(operations)=0 OR NOT operations <@ ARRAY['read','write','export','embed','agent','aggregate']::text[] THEN
            RAISE EXCEPTION 'Choose supported marking operations' USING ERRCODE='22023';
        END IF;
        INSERT INTO public.access_keys(tenant_id,project_id,dimension_id,value,name,sealed,default_operations)
        VALUES(tenant,p_project,dimension,value,label,coalesce((p_args->>'sealed')::boolean,false),operations) RETURNING id INTO identifier;
        RETURN lodge_private.marking_operator_key(p_project,identifier,p_actor);
    END IF;
    SELECT k.dimension_id INTO dimension FROM public.access_keys k JOIN public.access_dimensions d ON d.id=k.dimension_id
        WHERE k.id=p_key AND k.project_id=p_project AND d.kind='marking' AND d.key<>'lodge_system';
    IF NOT FOUND THEN RAISE EXCEPTION 'Marking is unavailable' USING ERRCODE='42501'; END IF;
    IF p_action='vocabulary.rename' THEN
        IF coalesce(label,'')='' OR length(label)>200 THEN RAISE EXCEPTION 'Choose a marking name' USING ERRCODE='22023'; END IF;
        IF p_args->'default_operations' IS NOT NULL AND p_args->'default_operations'<>'null'::jsonb THEN
            SELECT array_agg(DISTINCT v ORDER BY v) INTO operations FROM jsonb_array_elements_text(p_args->'default_operations') v;
            IF coalesce(cardinality(operations),0)=0 OR NOT operations <@ ARRAY['read','write','export','embed','agent','aggregate']::text[] THEN
                RAISE EXCEPTION 'Choose supported marking operations' USING ERRCODE='22023';
            END IF;
        END IF;
        UPDATE public.access_keys SET name=label,default_operations=coalesce(operations,default_operations),
            updated_at=clock_timestamp() WHERE id=p_key;
        RETURN lodge_private.marking_operator_key(p_project,p_key,p_actor);
    ELSIF p_action='vocabulary.delete' THEN
        DELETE FROM public.access_keys WHERE id=p_key;
        RETURN jsonb_build_object('deleted',true);
    ELSIF p_action='authority.list' THEN
        SELECT count(*) INTO total FROM public.access_key_authorities WHERE project_id=p_project
            AND dimension_id=dimension AND (key_id IS NULL OR key_id=p_key);
        SELECT coalesce(jsonb_agg(to_jsonb(a) ORDER BY a.id),'[]'::jsonb) INTO items FROM (
            SELECT a.id,a.key_id,a.holder_kind,a.holder_id,a.may_grant,a.may_assign,a.may_remove,a.created_at,
                coalesce(u.display_name,g.name,r.name) AS holder_name
            FROM public.access_key_authorities a LEFT JOIN public.users u ON a.holder_kind='user' AND u.id=a.holder_id
                LEFT JOIN public.groups g ON a.holder_kind='group' AND g.id=a.holder_id
                LEFT JOIN public.role_definitions r ON a.holder_kind='role' AND r.id=a.holder_id
            WHERE a.project_id=p_project AND a.dimension_id=dimension AND (a.key_id IS NULL OR a.key_id=p_key)
            ORDER BY a.id LIMIT page_size OFFSET start_at) a;
        RETURN jsonb_build_object('items',items,'total',total);
    ELSIF p_action='authority.set' THEN
        IF NOT (may_grant OR may_assign OR may_remove) OR NOT lodge_private.marking_holder_valid(p_project,recipient_kind,holder) THEN
            RAISE EXCEPTION 'Choose a valid operator and at least one authority' USING ERRCODE='22023';
        END IF;
        SELECT a.may_grant,a.may_assign,a.may_remove INTO current_authority FROM public.access_key_authorities a
            WHERE a.dimension_id=dimension AND a.key_id=p_key AND a.holder_kind=recipient_kind AND a.holder_id=holder;
        IF NOT lodge_private.marking_authority_change_allowed(p_project,p_key,dimension,p_actor,
            may_grant OR coalesce(current_authority.may_grant,false),
            may_assign OR coalesce(current_authority.may_assign,false),
            may_remove OR coalesce(current_authority.may_remove,false)) THEN
            RAISE EXCEPTION 'Current marking authority is required to change this authority' USING ERRCODE='42501';
        END IF;
        INSERT INTO public.access_key_authorities(tenant_id,project_id,dimension_id,key_id,holder_kind,holder_id,
            may_grant,may_assign,may_remove,created_by)
        VALUES(tenant,p_project,dimension,p_key,recipient_kind,holder,may_grant,may_assign,may_remove,p_actor)
        ON CONFLICT(dimension_id,key_id,holder_kind,holder_id) DO UPDATE SET may_grant=EXCLUDED.may_grant,
            may_assign=EXCLUDED.may_assign,may_remove=EXCLUDED.may_remove RETURNING id INTO identifier;
        RETURN jsonb_build_object('id',identifier);
    ELSIF p_action='authority.remove' THEN
        SELECT a.may_grant,a.may_assign,a.may_remove INTO current_authority FROM public.access_key_authorities a
            WHERE a.id=(p_args->>'authority_id')::uuid AND a.project_id=p_project
                AND a.dimension_id=dimension AND a.key_id=p_key;
        IF FOUND AND NOT lodge_private.marking_authority_change_allowed(p_project,p_key,dimension,p_actor,
            current_authority.may_grant,current_authority.may_assign,current_authority.may_remove) THEN
            RAISE EXCEPTION 'Current marking authority is required to change this authority' USING ERRCODE='42501';
        END IF;
        DELETE FROM public.access_key_authorities WHERE id=(p_args->>'authority_id')::uuid
            AND project_id=p_project AND dimension_id=dimension AND key_id=p_key RETURNING id INTO identifier;
        RETURN jsonb_build_object('removed',identifier IS NOT NULL);
    END IF;
    RAISE EXCEPTION 'Unsupported marking configuration' USING ERRCODE='22023';
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.configure_marking(uuid,uuid,uuid,text,jsonb) FROM PUBLIC;
