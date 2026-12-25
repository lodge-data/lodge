-- A signed administrative exception, with a frozen column allowlist. Request
-- connections remain subject to RLS outside this single, read-only receiver.
CREATE TABLE lodge_private.admin_export_manifest (
    mode text NOT NULL CHECK(mode IN ('user','tenant')),
    position integer NOT NULL,
    label text NOT NULL,
    table_name text NOT NULL,
    filter_column text NOT NULL,
    columns text[] NOT NULL,
    aliases jsonb NOT NULL,
    has_tenant boolean NOT NULL,
    query_kind text NOT NULL CHECK(query_kind IN ('direct','messages')),
    PRIMARY KEY(mode,label)
);
ALTER TABLE lodge_private.admin_export_manifest ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON lodge_private.admin_export_manifest FROM PUBLIC;

CREATE FUNCTION lodge_private.admin_user_export_authorized(p_actor uuid,p_tenant uuid)
RETURNS boolean LANGUAGE sql STABLE SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT EXISTS(SELECT 1 FROM public.users u WHERE u.id=p_actor AND u.is_active
      AND u.tenant_id IS NOT DISTINCT FROM p_tenant AND (u.is_admin OR EXISTS(
        SELECT 1 FROM public.tenant_role_grants g JOIN public.role_definitions r ON r.id=g.role_id
        WHERE g.tenant_id IS NOT DISTINCT FROM p_tenant AND r.tenant_id IS NOT DISTINCT FROM p_tenant
          AND r.project_id IS NULL AND r.scope='tenant'
          AND (g.user_id=u.id OR EXISTS(SELECT 1 FROM public.group_members gm
            JOIN public.groups grp ON grp.id=gm.group_id
            WHERE gm.user_id=u.id AND grp.id=g.group_id AND grp.tenant_id IS NOT DISTINCT FROM p_tenant
              AND (gm.tenant_id IS NULL OR gm.tenant_id IS NOT DISTINCT FROM p_tenant)))
          AND ((r.builtin AND r.key='tenant_admin')
            OR (NOT r.builtin AND r.capabilities::jsonb ? 'tenant.governance.manage')))))
$fn$;
REVOKE ALL ON FUNCTION lodge_private.admin_user_export_authorized(uuid,uuid) FROM PUBLIC;

CREATE FUNCTION lodge_admin_export(p_payload text,p_signature text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE receipt jsonb; person public.users%ROWTYPE; actor uuid; target uuid; tenant uuid;
    ambient uuid:=nullif(current_setting('lodge.tenant_id',true),'')::uuid;
    export_mode text; cap integer; system_admin boolean; section record; column_name text;
    columns_sql text; expression text; predicate text; statement text; all_rows jsonb;
    exported_rows jsonb; sections jsonb:='{}'::jsonb; row_count integer; truncated_any boolean:=false;
BEGIN
    receipt:=lodge_private.verify_auth_assertion(p_payload,p_signature,'lodge-db:admin-export');
    IF receipt-ARRAY['v','aud','iat','exp','nonce','actor','tenant','transaction','mode','target','max_rows']<>'{}'::jsonb THEN
        RAISE EXCEPTION 'Invalid administrative export request' USING ERRCODE='42501';
    END IF;
    actor:=(receipt->>'actor')::uuid; target:=(receipt->>'target')::uuid;
    export_mode:=receipt->>'mode'; cap:=(receipt->>'max_rows')::integer;
    SELECT * INTO person FROM public.users WHERE id=actor AND is_active;
    IF NOT FOUND OR target IS NULL OR export_mode IS NULL OR export_mode NOT IN ('user','tenant')
      OR cap IS NULL OR cap NOT BETWEEN 1 AND 100000
      OR current_setting('lodge.principal_kind',true) IS DISTINCT FROM 'user'
      OR actor::text IS DISTINCT FROM current_setting('lodge.principal_id',true)
      OR (receipt->>'tenant')::uuid IS DISTINCT FROM ambient
      OR receipt->>'transaction' IS DISTINCT FROM pg_current_xact_id()::text THEN
        RAISE EXCEPTION 'Current administrative export authority is required' USING ERRCODE='42501';
    END IF;
    system_admin:=person.is_admin AND person.tenant_id IS NULL;
    IF export_mode='tenant' THEN
        IF NOT system_admin OR ambient IS NOT NULL OR NOT EXISTS(SELECT 1 FROM public.tenants WHERE id=target) THEN
            RAISE EXCEPTION 'Current system administrator authority is required' USING ERRCODE='42501';
        END IF;
        tenant:=target;
    ELSE
        SELECT u.tenant_id INTO tenant FROM public.users u WHERE u.id=target;
        IF NOT FOUND OR (ambient IS NOT NULL AND ambient IS DISTINCT FROM tenant)
          OR (NOT system_admin AND (ambient IS DISTINCT FROM tenant
            OR NOT lodge_private.admin_user_export_authorized(actor,tenant))) THEN
            RAISE EXCEPTION 'Current tenant governance authority is required' USING ERRCODE='42501';
        END IF;
    END IF;

    FOR section IN SELECT * FROM lodge_private.admin_export_manifest m WHERE m.mode=export_mode ORDER BY m.position
    LOOP
        columns_sql:='';
        FOREACH column_name IN ARRAY section.columns LOOP
            expression:=format('t.%I AS %I',column_name,coalesce(section.aliases->>column_name,column_name));
            IF section.table_name='messages' AND column_name='metadata' THEN
                expression:=format('(t.%I::jsonb - ARRAY[''full_messages'',''model_session_state'']::text[]) AS %I',
                    column_name,coalesce(section.aliases->>column_name,column_name));
            ELSIF section.table_name IN ('entities','entity_relationships') AND column_name IN ('properties','context_summary') THEN
                predicate:=CASE section.table_name WHEN 'entities' THEN 'p.entity_id=t.id' ELSE 'p.relationship_id=t.id' END
                    ||' AND p.project_id=t.project_id AND p.tenant_id IS NOT DISTINCT FROM t.tenant_id';
                IF column_name='properties' THEN
                    expression:='coalesce(t.properties::jsonb,''{}''::jsonb)||coalesce((SELECT jsonb_object_agg(p.property_name,p.value) '
                        ||'FROM public.entity_restricted_properties p WHERE '||predicate
                        ||' AND p.property_name<>''__lodge_context_summary__''),''{}''::jsonb) AS properties';
                ELSE
                    expression:='coalesce((SELECT p.value #>> ''{}'' FROM public.entity_restricted_properties p WHERE '
                        ||predicate||' AND p.property_name=''__lodge_context_summary__''),t.context_summary) AS context_summary';
                END IF;
            END IF;
            columns_sql:=columns_sql||CASE WHEN columns_sql='' THEN '' ELSE ',' END||expression;
        END LOOP;
        IF section.query_kind='messages' AND export_mode='user' THEN
            predicate:='EXISTS(SELECT 1 FROM public.conversations c WHERE c.id=t.conversation_id '
                ||'AND c.user_id=$1 AND c.tenant_id IS NOT DISTINCT FROM $2)';
        ELSIF section.query_kind='direct' THEN
            predicate:=format('t.%I=$1',section.filter_column);
        ELSE RAISE EXCEPTION 'Unsupported export manifest entry' USING ERRCODE='23514'; END IF;
        IF section.has_tenant THEN predicate:=predicate||' AND t.tenant_id IS NOT DISTINCT FROM $2'; END IF;
        statement:=format('SELECT coalesce(jsonb_agg(to_jsonb(q)),''[]''::jsonb) FROM '
            ||'(SELECT %s FROM public.%I t WHERE %s ORDER BY t.id LIMIT $3) q',
            columns_sql,section.table_name,predicate);
        EXECUTE statement INTO all_rows USING target,tenant,cap+1;
        row_count:=jsonb_array_length(all_rows);
        SELECT coalesce(jsonb_agg(value ORDER BY ord),'[]'::jsonb) INTO exported_rows
        FROM jsonb_array_elements(all_rows) WITH ORDINALITY entry(value,ord) WHERE ord<=cap;
        sections:=sections||jsonb_build_object(section.label,jsonb_build_object(
            'rows',exported_rows,'count',least(row_count,cap),'truncated',row_count>cap));
        truncated_any:=truncated_any OR row_count>cap;
    END LOOP;
    RETURN jsonb_build_object('sections',sections,'truncated_any',truncated_any);
END
$fn$;
REVOKE ALL ON FUNCTION lodge_admin_export(text,text) FROM PUBLIC;
