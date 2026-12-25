-- Short-circuit protected access input checks when a statement touches no
-- project with enabled rules for this input kind, or updates no field any
-- concerning rule watches. Preserves every check from 0704b, 0790, 0795, 0946.
CREATE OR REPLACE FUNCTION lodge_private.guard_grant_input_statement()
 RETURNS trigger
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'public', 'pg_temp'
AS $function$
DECLARE
    root_kind text := TG_ARGV[0];
    input_kind text := CASE WHEN TG_ARGV[0]='bundled_relationship' THEN 'relationship' ELSE TG_ARGV[0] END;
    changes_sql text;
    rule record;
    project uuid;
    path text[];
    field_test text;
    denied boolean;
    projects uuid[];
    operation text;
    admitted record;
    changed_ids uuid[];
    family text[];
    changed_top text[] := '{}'::text[];
    changed_props text[] := '{}'::text[];
    rule_changed boolean;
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
    IF root_kind='bundled_relationship' THEN
        -- One relationship row per bundled observation, keyed by namespace and
        -- id: the same semantic projection a physical relationship row has.
        changes_sql := replace(replace($bundled$
            WITH o AS (%OBS:lodge_old_inputs%), n AS (%OBS:lodge_new_inputs%)
            SELECT o.row AS before, n.row AS after
            FROM o FULL JOIN n ON o.scope = n.scope AND o.id = n.id
        $bundled$, '%OBS:lodge_old_inputs%', CASE WHEN TG_OP='INSERT' THEN 'SELECT NULL::uuid AS scope,NULL::uuid AS id,NULL::jsonb AS row WHERE false'
            ELSE lodge_private.bundled_input_rows_sql('lodge_old_inputs') END),
            '%OBS:lodge_new_inputs%', CASE WHEN TG_OP='DELETE' THEN 'SELECT NULL::uuid AS scope,NULL::uuid AS id,NULL::jsonb AS row WHERE false'
            ELSE lodge_private.bundled_input_rows_sql('lodge_new_inputs') END);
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
    -- Skip semantic projection, family expansion, and rule scanning when no
    -- enabled rule in the touched project(s) watches this input kind.
    IF projects IS NULL OR NOT EXISTS (
        SELECT 1 FROM public.access_rules r
        WHERE r.project_id=ANY(projects) AND r.enabled AND r.kind IN ('grant','classification')
          AND coalesce(r.definition->>'target','record')<>'table_rows'
          AND (input_kind=ANY(r.watch_kinds)
            OR (root_kind='property_value' AND r.watch_kinds && ARRAY['entity','relationship'])
            OR (root_kind='asset_edge' AND jsonb_path_exists(r.definition, '$.** ? (@.domain == "lineage")')))
    ) THEN
        RETURN NULL;
    END IF;
    -- Compute the changed top-level and property keys once across the statement.
    -- Timestamp and access-tuple-only updates can change no rule's inputs, and
    -- any rule whose watched paths do not intersect these keys cannot match.
    IF TG_OP='UPDATE' AND root_kind<>'asset_edge' THEN
        EXECUTE format($diff$
            WITH pairs AS (
                SELECT CASE WHEN $1='property_value' THEN before ELSE lodge_private.grant_input_semantic($1,before) END AS b,
                       CASE WHEN $1='property_value' THEN after ELSE lodge_private.grant_input_semantic($1,after) END AS a
                FROM (%s) changed
            ), top_keys AS (
                SELECT DISTINCT k FROM pairs
                CROSS JOIN LATERAL (
                    SELECT '__null_side__' AS k WHERE b IS NULL OR a IS NULL
                    UNION ALL
                    SELECT key AS k
                    FROM (
                        SELECT jsonb_object_keys(b) AS key
                        UNION
                        SELECT jsonb_object_keys(a) AS key
                    ) keys
                    WHERE b IS NOT NULL AND a IS NOT NULL
                      AND key NOT IN ('updated_at','own_access_tuple_id','access_tuple_id')
                      AND (b -> key) IS DISTINCT FROM (a -> key)
                ) diff_top
            ), prop_keys AS (
                SELECT DISTINCT k FROM pairs
                CROSS JOIN LATERAL (
                    SELECT '__non_object_props__' AS k
                    WHERE b IS NOT NULL AND a IS NOT NULL
                      AND ((b ? 'properties' AND b->'properties' IS NOT NULL AND jsonb_typeof(b->'properties') NOT IN ('object','null'))
                        OR (a ? 'properties' AND a->'properties' IS NOT NULL AND jsonb_typeof(a->'properties') NOT IN ('object','null')))
                    UNION ALL
                    SELECT key AS k
                    FROM (
                        SELECT jsonb_object_keys(CASE WHEN jsonb_typeof(b->'properties')='object' THEN b->'properties' ELSE '{}'::jsonb END) AS key
                        UNION
                        SELECT jsonb_object_keys(CASE WHEN jsonb_typeof(a->'properties')='object' THEN a->'properties' ELSE '{}'::jsonb END) AS key
                    ) pkeys
                    WHERE b IS NOT NULL AND a IS NOT NULL
                      AND (b->'properties'->key) IS DISTINCT FROM (a->'properties'->key)
                ) diff_props
            )
            SELECT coalesce((SELECT array_agg(k) FROM top_keys), '{}'::text[]),
                   coalesce((SELECT array_agg(k) FROM prop_keys), '{}'::text[])
        $diff$,changes_sql) INTO changed_top, changed_props USING input_kind;
        IF cardinality(changed_top) = 0 THEN
            RETURN NULL;
        END IF;
    END IF;
    -- A classification rule that selects records by id, and reads nothing but
    -- the selected record itself, has no inputs on any other record.
    IF root_kind IN ('entity','relationship') THEN
        EXECUTE CASE TG_OP WHEN 'INSERT' THEN 'SELECT array_agg(id) FROM lodge_new_inputs'
            WHEN 'DELETE' THEN 'SELECT array_agg(id) FROM lodge_old_inputs'
            ELSE 'SELECT array_agg(id) FROM (SELECT id FROM lodge_old_inputs UNION SELECT id FROM lodge_new_inputs) ids' END
            INTO changed_ids;
        family := lodge_private.access_family_ids(projects,input_kind,changed_ids);
    END IF;
    -- Most projects have no relationship-based grants. Avoid serializing their
    -- complete row payloads or consulting the rules for every content row.
    FOR rule IN SELECT r.id,r.version,r.project_id,r.definition,r.kind FROM public.access_rules r
        WHERE r.project_id=ANY(projects) AND r.enabled AND r.kind IN ('grant','classification') AND coalesce(r.definition->>'target','record')<>'table_rows' AND (input_kind=ANY(r.watch_kinds) OR (root_kind='property_value' AND r.watch_kinds && ARRAY['entity','relationship']) OR (root_kind='asset_edge' AND jsonb_path_exists(r.definition, '$.** ? (@.domain == "lineage")')))
          AND (family IS NULL OR r.id IN (SELECT lodge_private.rules_concerning(projects,family,true)))
    LOOP
        project := rule.project_id;
        operation := CASE rule.kind WHEN 'grant' THEN 'grant_inputs' ELSE 'classification_inputs' END;
        rule_changed := (TG_OP <> 'UPDATE' OR root_kind = 'asset_edge' OR '__null_side__' = ANY(changed_top));
        field_test := '(b IS NULL OR a IS NULL OR (b->''project_branch_id'') IS DISTINCT FROM (a->''project_branch_id''))';
        FOREACH path SLICE 1 IN ARRAY ARRAY[
            ARRAY['id'],ARRAY['project_id'],ARRAY['tenant_id'],ARRAY['entity_type'],
            ARRAY['relationship_type'],ARRAY['from_entity_id'],ARRAY['to_entity_id'],
            ARRAY['archived_at'],ARRAY['project_branch_id']
        ] LOOP
            IF NOT rule_changed AND path[1] = ANY(changed_top) THEN
                rule_changed := true;
            END IF;
            field_test := field_test || format(' OR (b #> %L::text[]) IS DISTINCT FROM (a #> %L::text[])',path,path);
        END LOOP;
        FOR path IN
            SELECT ARRAY(SELECT jsonb_array_elements_text(v->'path'))
                FROM jsonb_path_query(rule.definition, '$.** ? (@.source == "field")') AS v
            UNION SELECT ARRAY(SELECT jsonb_array_elements_text(c->'path'))
                FROM jsonb_array_elements(rule.definition->'selector'->'conditions') c
        LOOP
            IF NOT rule_changed THEN
                IF path IS NULL OR cardinality(path) = 0 THEN
                    rule_changed := true;
                ELSIF path[1] = ANY(changed_top) THEN
                    IF path[1] <> 'properties'
                       OR cardinality(path) < 2
                       OR '__non_object_props__' = ANY(changed_props)
                       OR path[2] = ANY(changed_props) THEN
                        rule_changed := true;
                    END IF;
                END IF;
            END IF;
            field_test := field_test || format(' OR (b #> %L::text[]) IS DISTINCT FROM (a #> %L::text[])',path,path);
        END LOOP;
        IF NOT rule_changed THEN
            CONTINUE;
        END IF;
        IF root_kind='asset_edge' THEN
            field_test := 'b IS DISTINCT FROM a';
        ELSIF input_kind='relationship' OR root_kind='property_value' THEN
            field_test := format('(%s) AND lodge_private.rule_reads_input_type(%L::jsonb,$2,b,a)',
                field_test, rule.definition);
        END IF;
        EXECUTE format($query$
            SELECT EXISTS (
                SELECT 1 FROM (%s) changed
                CROSS JOIN LATERAL (SELECT CASE WHEN $2='property_value' THEN before ELSE lodge_private.grant_input_semantic($2,before) END b,
                    CASE WHEN $2='property_value' THEN after ELSE lodge_private.grant_input_semantic($2,after) END a) semantic
                WHERE (coalesce(a,b)->>'project_id')::uuid=$1
                  AND (%s)
                  AND (before IS NOT NULL OR ($3='grant_inputs' AND lodge_private.grant_insert_protected($4,$2,a)))
                  AND NOT coalesce(lodge_private.grant_input_write_allowed($1,CASE WHEN $2='property_value' THEN coalesce(a,b)->>'__input_kind' ELSE $2 END,coalesce(a,b),$3,$4),false)
            )
        $query$,changes_sql,field_test) INTO denied USING project,input_kind,operation,rule.id;
        IF denied THEN
            RAISE EXCEPTION 'Changing protected access inputs requires current authority or an approved source'
                USING ERRCODE='42501', DETAIL=format('access rule %s', rule.id);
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
        $admit$,changes_sql,field_test) USING project,input_kind,operation,rule.id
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
$function$;
REVOKE ALL ON FUNCTION lodge_private.guard_grant_input_statement() FROM PUBLIC;
