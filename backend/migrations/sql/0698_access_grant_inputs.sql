CREATE FUNCTION lodge_private.grant_asset_project(p_kind text,p_id uuid) RETURNS uuid
LANGUAGE plpgsql STABLE SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE target_table text := lodge_private.access_asset_table(p_kind); project uuid;
BEGIN
    IF target_table IS NULL THEN RETURN NULL; END IF;
    EXECUTE format('SELECT project_id FROM public.%I WHERE id=$1',target_table) INTO project USING p_id;
    RETURN project;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.grant_asset_project(text,uuid) FROM PUBLIC;

-- Grant-driving content is an authorization input even when a worker owns the
-- database connection. One transition-table guard checks the complete statement.
CREATE FUNCTION lodge_private.grant_input_semantic(p_kind text,p_row jsonb) RETURNS jsonb
LANGUAGE sql STABLE SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT CASE WHEN p_kind IN ('entity','relationship') AND p_row IS NOT NULL THEN
        p_row || jsonb_build_object('properties',coalesce((
            SELECT jsonb_object_agg(p.property_name,p.value) FROM public.entity_restricted_properties p
            WHERE (p_kind='entity' AND p.entity_id=(p_row->>'id')::uuid)
               OR (p_kind='relationship' AND p.relationship_id=(p_row->>'id')::uuid)
        ),'{}'::jsonb) || coalesce(p_row->'properties','{}'::jsonb)) ||
        CASE WHEN p_kind='entity' THEN jsonb_build_object('context_summary',coalesce((
            SELECT p.value #>> '{}' FROM public.entity_restricted_properties p
            WHERE p.entity_id=(p_row->>'id')::uuid AND p.property_name='__lodge_context_summary__'
        ),p_row->>'context_summary')) ELSE '{}'::jsonb END ELSE p_row END
$fn$;

CREATE FUNCTION lodge_private.grant_input_write_allowed(p_project uuid,p_kind text,p_row jsonb,p_operation text)
RETURNS boolean LANGUAGE sql STABLE SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT public.lodge_access_admin_write_allowed(p_project,p_operation,p_kind||':'||(p_row->>'id'))
       OR public.lodge_access_admin_write_allowed(p_project,p_operation,
            'mapping:'||(p_row->>'source_mapping_id')||':'||(p_row->>'source_materialization_id'))
$fn$;

CREATE FUNCTION lodge_private.property_input_projection(p_semantic jsonb,p_base jsonb,p_name text,p_value jsonb)
RETURNS jsonb LANGUAGE sql IMMUTABLE SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT CASE WHEN p_name='__lodge_context_summary__' THEN
        p_semantic || jsonb_build_object('context_summary',CASE WHEN p_value IS NOT NULL
            THEN p_value->'value' ELSE coalesce(p_base->'context_summary','""'::jsonb) END)
    ELSE p_semantic || jsonb_build_object('properties', ((p_semantic->'properties') - p_name) ||
        CASE WHEN p_value IS NOT NULL THEN jsonb_build_object(p_name,p_value->'value')
             WHEN p_base->'properties' ? p_name THEN jsonb_build_object(p_name,p_base->'properties'->p_name)
             ELSE '{}'::jsonb END) END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.property_input_projection(jsonb,jsonb,text,jsonb) FROM PUBLIC;

CREATE FUNCTION lodge_private.guard_grant_input_statement() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE
    root_kind text := TG_ARGV[0];
    changes_sql text;
    rule record;
    project uuid;
    path text[];
    field_test text;
    denied boolean;
    projects uuid[];
    operation text;
    admitted record;
BEGIN
    IF TG_OP='UPDATE' THEN
        changes_sql := 'SELECT to_jsonb(o) AS before,to_jsonb(n) AS after FROM lodge_old_inputs o JOIN lodge_new_inputs n USING(id)';
    ELSIF TG_OP='INSERT' THEN
        changes_sql := 'SELECT NULL::jsonb AS before,to_jsonb(n) AS after FROM lodge_new_inputs n';
    ELSE
        changes_sql := 'SELECT to_jsonb(o) AS before,NULL::jsonb AS after FROM lodge_old_inputs o';
    END IF;
    IF root_kind='property_value' THEN
        changes_sql := format($properties$
            SELECT lodge_private.property_input_projection(semantic,root,p->>'property_name',before) AS before,
                   lodge_private.property_input_projection(semantic,root,p->>'property_name',after) AS after
            FROM (%s) changed
            CROSS JOIN LATERAL (SELECT coalesce(after,before) AS p) payload
            LEFT JOIN public.entities e ON e.id=(p->>'entity_id')::uuid
            LEFT JOIN public.entity_relationships r ON r.id=(p->>'relationship_id')::uuid
            CROSS JOIN LATERAL (SELECT coalesce(to_jsonb(e),to_jsonb(r)) ||
                jsonb_build_object('__input_kind',CASE WHEN e.id IS NOT NULL THEN 'entity' ELSE 'relationship' END) AS root) parent
            CROSS JOIN LATERAL (SELECT lodge_private.grant_input_semantic(root->>'__input_kind',root) AS semantic) expanded
            WHERE root->>'id' IS NOT NULL
        $properties$,changes_sql);
    END IF;
    IF root_kind='asset_edge' THEN
        IF NOT EXISTS (SELECT 1 FROM public.access_rules WHERE enabled AND coalesce(definition->>'target','record')<>'table_rows' AND
            jsonb_path_exists(definition, '$.** ? (@.domain == "lineage")')) THEN
            RETURN NULL;
        END IF;
        changes_sql := format($edges$
            SELECT before || jsonb_build_object('project_id',p) AS before,
                   after || jsonb_build_object('project_id',p) AS after
            FROM (%s) changed CROSS JOIN LATERAL (
                SELECT DISTINCT unnest(ARRAY[
                    lodge_private.grant_asset_project(before->>'upstream_kind',(before->>'upstream_id')::uuid),
                    lodge_private.grant_asset_project(before->>'downstream_kind',(before->>'downstream_id')::uuid),
                    lodge_private.grant_asset_project(after->>'upstream_kind',(after->>'upstream_id')::uuid),
                    lodge_private.grant_asset_project(after->>'downstream_kind',(after->>'downstream_id')::uuid)
                ]) AS p
            ) projects WHERE p IS NOT NULL
        $edges$,changes_sql);
        EXECUTE format('SELECT array_agg(DISTINCT (coalesce(after,before)->>''project_id'')::uuid) FROM (%s) changes',changes_sql)
            INTO projects;
    ELSE
        EXECUTE CASE WHEN TG_OP='DELETE'
            THEN 'SELECT array_agg(DISTINCT project_id) FROM lodge_old_inputs'
            ELSE 'SELECT array_agg(DISTINCT project_id) FROM lodge_new_inputs' END INTO projects;
    END IF;
    -- Most projects have no relationship-based grants. Avoid serializing their
    -- complete row payloads or consulting the rules for every content row.
    FOR rule IN SELECT r.id,r.version,r.project_id,r.definition,r.kind FROM public.access_rules r
        WHERE r.project_id=ANY(projects) AND r.enabled AND r.kind IN ('grant','classification') AND coalesce(r.definition->>'target','record')<>'table_rows' AND (root_kind=ANY(r.watch_kinds) OR (root_kind='property_value' AND r.watch_kinds && ARRAY['entity','relationship']) OR (root_kind='asset_edge' AND jsonb_path_exists(r.definition, '$.** ? (@.domain == "lineage")')))
    LOOP
        project := rule.project_id;
        operation := CASE rule.kind WHEN 'grant' THEN 'grant_inputs' ELSE 'classification_inputs' END;
        field_test := '(b IS NULL OR a IS NULL OR (b->''project_branch_id'') IS DISTINCT FROM (a->''project_branch_id''))';
        FOREACH path SLICE 1 IN ARRAY ARRAY[
            ARRAY['id'],ARRAY['project_id'],ARRAY['tenant_id'],ARRAY['entity_type'],
            ARRAY['relationship_type'],ARRAY['from_entity_id'],ARRAY['to_entity_id'],
            ARRAY['archived_at'],ARRAY['project_branch_id']
        ] LOOP
            field_test := field_test || format(' OR (b #> %L::text[]) IS DISTINCT FROM (a #> %L::text[])',path,path);
        END LOOP;
        FOR path IN
            SELECT ARRAY(SELECT jsonb_array_elements_text(v->'path'))
                FROM jsonb_path_query(rule.definition, '$.** ? (@.source == "field")') AS v
            UNION SELECT ARRAY(SELECT jsonb_array_elements_text(c->'path'))
                FROM jsonb_array_elements(rule.definition->'selector'->'conditions') c
        LOOP
            field_test := field_test || format(' OR (b #> %L::text[]) IS DISTINCT FROM (a #> %L::text[])',path,path);
        END LOOP;
        IF root_kind='asset_edge' THEN
            field_test := 'b IS DISTINCT FROM a';
        END IF;
        EXECUTE format($query$
            SELECT EXISTS (
                SELECT 1 FROM (%s) changed
                CROSS JOIN LATERAL (SELECT CASE WHEN $2='property_value' THEN before ELSE lodge_private.grant_input_semantic($2,before) END b,
                    CASE WHEN $2='property_value' THEN after ELSE lodge_private.grant_input_semantic($2,after) END a) semantic
                WHERE (coalesce(a,b)->>'project_id')::uuid=$1
                  AND (%s)
                  AND ($3='grant_inputs' OR before IS NOT NULL)
                  AND NOT coalesce(lodge_private.grant_input_write_allowed($1,CASE WHEN $2='property_value' THEN coalesce(a,b)->>'__input_kind' ELSE $2 END,coalesce(a,b),$3,$4),false)
            )
        $query$,changes_sql,field_test) INTO denied USING project,root_kind,operation,rule.id;
        IF denied THEN
            RAISE EXCEPTION 'Changing protected access inputs requires current authority or an approved source'
                USING ERRCODE='42501';
        END IF;
        FOR admitted IN EXECUTE format($admit$
            SELECT kind,jsonb_agg(a || jsonb_build_object('asset_kind',kind)) AS rows FROM (
                SELECT a,b,CASE WHEN $2='property_value' THEN coalesce(a,b)->>'__input_kind' ELSE $2 END AS kind
                FROM (%s) changed CROSS JOIN LATERAL (
                    SELECT CASE WHEN $2='property_value' THEN before ELSE lodge_private.grant_input_semantic($2,before) END b,
                           CASE WHEN $2='property_value' THEN after ELSE lodge_private.grant_input_semantic($2,after) END a
                ) semantic
            ) inputs WHERE a IS NOT NULL AND (a->>'project_id')::uuid=$1 
              AND (%s) AND lodge_private.grant_input_write_allowed($1,kind,a,$3,$4)
            GROUP BY kind
        $admit$,changes_sql,field_test) USING project,root_kind,operation,rule.id
        LOOP
            PERFORM lodge_private.attest_guarded_access_inputs(rule.id,rule.version,admitted.kind,admitted.rows);
        END LOOP;
        IF root_kind='asset_edge' THEN
            PERFORM lodge_private.revoke_rule_grants(project);
            PERFORM lodge_private.enqueue_principal_work(NULL,project,NULL,NULL);
        END IF;
    END LOOP;
    RETURN NULL;
END
$fn$;

REVOKE ALL ON FUNCTION lodge_private.grant_input_semantic(text,jsonb) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.grant_input_write_allowed(uuid,text,jsonb,text) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.guard_grant_input_statement() FROM PUBLIC;
