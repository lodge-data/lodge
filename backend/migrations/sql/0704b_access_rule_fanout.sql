-- Rule fan-out stays proportional to the rules that can concern a record.
-- A classification rule whose selector names records by id can classify only
-- those records, so a change to any other record neither holds it for that rule
-- nor runs that rule's input guard. Installed before 0705, whose conversion
-- turns every record with stored subject evidence into its own exact-ID rule,
-- and replayed by 0750a for databases that already ran 0705..0721.

-- Every id the evaluator can see for these records: the physical ids, their
-- logical asset, and every branch instance of that logical asset.
CREATE OR REPLACE FUNCTION lodge_private.access_family_ids(p_projects uuid[],p_kind text,p_ids uuid[])
RETURNS text[] LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
    WITH logical AS (
        SELECT unnest(p_ids) AS id
        UNION SELECT i.logical_asset_id FROM lodge_private.asset_access_instances i
        WHERE i.project_id=ANY(p_projects) AND i.asset_kind=p_kind AND i.asset_id=ANY(p_ids)
    )
    SELECT coalesce(array_agg(DISTINCT family.id::text),'{}'::text[]) FROM (
        SELECT id FROM logical
        UNION SELECT i.asset_id FROM lodge_private.asset_access_instances i JOIN logical l
            ON i.project_id=ANY(p_projects) AND i.asset_kind=p_kind AND i.logical_asset_id=l.id
    ) family
$fn$;
REVOKE ALL ON FUNCTION lodge_private.access_family_ids(uuid[],text,uuid[]) FROM PUBLIC;

-- False only when a positive id condition (equals, in) names none of the ids.
-- The evaluator compares the record's id string exactly, as this does.
CREATE OR REPLACE FUNCTION lodge_private.rule_may_select_ids(p_definition jsonb,p_ids text[])
RETURNS boolean LANGUAGE sql IMMUTABLE SET search_path=pg_catalog AS $fn$
    SELECT NOT EXISTS (
        SELECT 1 FROM jsonb_array_elements(coalesce(p_definition#>'{selector,conditions}','[]'::jsonb)) c
        WHERE c->'path'='["id"]'::jsonb AND c->>'operator' IN ('equals','in')
          AND NOT EXISTS (
              SELECT 1 FROM jsonb_array_elements(c->'values') v
              WHERE jsonb_typeof(v)='string' AND (v#>>'{}')=ANY(p_ids)
          )
    )
$fn$;
REVOKE ALL ON FUNCTION lodge_private.rule_may_select_ids(jsonb,text[]) FROM PUBLIC;

-- The ids a rule's first positive id condition names, or NULL when its
-- selector names no ids. rule_may_select_ids rechecks every condition.
CREATE OR REPLACE FUNCTION lodge_private.rule_selector_ids(p_definition jsonb)
RETURNS text[] LANGUAGE sql IMMUTABLE SET search_path=pg_catalog AS $fn$
    SELECT ARRAY(SELECT v#>>'{}' FROM jsonb_array_elements(c->'values') v WHERE jsonb_typeof(v)='string')
    FROM jsonb_array_elements(CASE WHEN jsonb_typeof(p_definition#>'{selector,conditions}')='array'
        THEN p_definition#>'{selector,conditions}' ELSE '[]'::jsonb END) WITH ORDINALITY AS e(c,position)
    WHERE c->'path'='["id"]'::jsonb AND c->>'operator' IN ('equals','in')
    ORDER BY position LIMIT 1
$fn$;
REVOKE ALL ON FUNCTION lodge_private.rule_selector_ids(jsonb) FROM PUBLIC;

-- Each rule's id scope, indexed so the rules that can concern a record are
-- found without reading every rule. access_rules itself stays free of
-- expression indexes, which row security would bar from use.
-- reads_related: values from related records are inputs a rule reads from
-- records it does not select.
CREATE TABLE IF NOT EXISTS lodge_private.access_rule_scopes (
    rule_id uuid PRIMARY KEY REFERENCES public.access_rules(id) ON DELETE CASCADE,
    project_id uuid NOT NULL,
    selector_ids text[],
    reads_related boolean NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_access_rule_scopes_ids ON lodge_private.access_rule_scopes
    USING gin (selector_ids);
CREATE INDEX IF NOT EXISTS ix_access_rule_scopes_unscoped ON lodge_private.access_rule_scopes(project_id)
    WHERE selector_ids IS NULL;
CREATE INDEX IF NOT EXISTS ix_access_rule_scopes_related ON lodge_private.access_rule_scopes(project_id)
    WHERE selector_ids IS NOT NULL AND reads_related;
ALTER TABLE lodge_private.access_rule_scopes ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON lodge_private.access_rule_scopes FROM PUBLIC;

CREATE OR REPLACE FUNCTION lodge_private.sync_access_rule_scope() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
BEGIN
    INSERT INTO lodge_private.access_rule_scopes(rule_id,project_id,selector_ids,reads_related)
    VALUES (NEW.id,NEW.project_id,lodge_private.rule_selector_ids(NEW.definition),
        jsonb_path_exists(NEW.definition,'$.** ? (@.source == "related")'))
    ON CONFLICT (rule_id) DO UPDATE SET project_id=EXCLUDED.project_id,
        selector_ids=EXCLUDED.selector_ids,reads_related=EXCLUDED.reads_related;
    RETURN NULL;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.sync_access_rule_scope() FROM PUBLIC;
-- The trigger and the backfill run from the migration (rule_scope_steps): the
-- trigger takes a lock on access_rules, so it is retried on a short timeout,
-- and the backfill follows it so no rule written in between is missed.

-- Rules that can concern records with these ids: every rule whose selector
-- names no ids, and each id-scoped rule naming one of them. With p_inputs,
-- also id-scoped rules that read related records, whose inputs live on
-- records they do not select.
CREATE OR REPLACE FUNCTION lodge_private.rules_concerning(p_projects uuid[],p_family text[],p_inputs boolean)
RETURNS SETOF uuid LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT s.rule_id FROM lodge_private.access_rule_scopes s
    WHERE s.project_id=ANY(p_projects) AND s.selector_ids IS NULL
    UNION
    SELECT s.rule_id FROM lodge_private.access_rule_scopes s JOIN public.access_rules r ON r.id=s.rule_id
    WHERE s.project_id=ANY(p_projects) AND s.selector_ids && p_family
      AND lodge_private.rule_may_select_ids(r.definition,p_family)
    UNION
    SELECT s.rule_id FROM lodge_private.access_rule_scopes s
    WHERE p_inputs AND s.project_id=ANY(p_projects) AND s.selector_ids IS NOT NULL AND s.reads_related
$fn$;
REVOKE ALL ON FUNCTION lodge_private.rules_concerning(uuid[],text[],boolean) FROM PUBLIC;

CREATE OR REPLACE FUNCTION lodge_private.hold_access_record(p_project uuid,p_kind text,p_id uuid)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE
    rule record;
    family text[] := lodge_private.access_family_ids(ARRAY[p_project],p_kind,ARRAY[p_id]);
BEGIN
    FOR rule IN SELECT r.id FROM public.access_rules r WHERE r.project_id=p_project AND r.enabled
        AND r.kind='classification' AND coalesce(r.definition->>'target','record')='record'
        AND (r.definition #> '{selector,asset_kinds}') ? p_kind
        AND r.id IN (SELECT lodge_private.rules_concerning(ARRAY[p_project],family,false))
    LOOP
        PERFORM lodge_private.hold_rule_access_record(p_project,p_kind,p_id,rule.id);
    END LOOP;
END
$fn$;

CREATE OR REPLACE FUNCTION lodge_private.guard_grant_input_statement()
 RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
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
    unchanged boolean;
    changed_ids uuid[];
    family text[];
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
    -- Every field test below compares a row's semantic projection before and
    -- after the write. An update that leaves each projection identical (an
    -- access recompute, a timestamp) can change no rule's inputs.
    IF TG_OP='UPDATE' AND root_kind<>'asset_edge' THEN
        EXECUTE format($unchanged$
            SELECT NOT EXISTS (
                SELECT 1 FROM (%s) changed
                CROSS JOIN LATERAL (SELECT CASE WHEN $1='property_value' THEN before ELSE lodge_private.grant_input_semantic($1,before) END b,
                    CASE WHEN $1='property_value' THEN after ELSE lodge_private.grant_input_semantic($1,after) END a) semantic
                WHERE b IS NULL OR a IS NULL OR b IS DISTINCT FROM a
            )
        $unchanged$,changes_sql) INTO unchanged USING input_kind;
        IF unchanged THEN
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
        $query$,changes_sql,field_test) INTO denied USING project,input_kind,operation,rule.id;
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
$fn$;
REVOKE ALL ON FUNCTION lodge_private.guard_grant_input_statement() FROM PUBLIC;
