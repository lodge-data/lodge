-- Withdrawing input approval or its current authority closes the affected
-- records in the writer's transaction, before asynchronous reevaluation.
CREATE FUNCTION lodge_private.invalidate_classification_approvals() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE changed jsonb; project uuid; tenant uuid; actor uuid; selected_rule uuid;
    affected record; target record;
BEGIN
    IF TG_OP='INSERT' THEN RETURN NULL; END IF;
    IF TG_TABLE_NAME='access_input_approvals' AND TG_OP='UPDATE'
       AND (to_jsonb(NEW)->'revoked_at') IS NOT DISTINCT FROM (to_jsonb(OLD)->'revoked_at') THEN RETURN NULL; END IF;
    FOR changed IN SELECT to_jsonb(OLD) UNION SELECT to_jsonb(NEW) WHERE TG_OP='UPDATE'
    LOOP
        project:=nullif(changed->>'project_id','')::uuid;
        tenant:=nullif(changed->>'tenant_id','')::uuid;
        actor:=nullif(CASE WHEN TG_TABLE_NAME='users' THEN changed->>'id'
            ELSE changed->>'user_id' END,'')::uuid;
        selected_rule:=CASE WHEN TG_TABLE_NAME='access_input_approvals'
            THEN (changed->>'rule_id')::uuid END;
        FOR affected IN
            SELECT r.id,r.project_id,r.tenant_id,r.version,r.definition FROM public.access_rules r
            WHERE r.enabled AND r.kind='classification'
              AND coalesce(r.definition->>'target','record')='record'
              AND (project IS NULL OR r.project_id=project)
              AND (tenant IS NULL OR r.tenant_id=tenant)
              AND (jsonb_array_length(coalesce(r.definition #> '{selector,conditions}','[]'::jsonb))>0
                  OR jsonb_path_exists(r.definition,'$.** ? (@.source == "field" || @.source == "identifier" || @.source == "related")'))
              AND (r.id=selected_rule OR (selected_rule IS NULL AND EXISTS (
                  SELECT 1 FROM public.access_input_approvals a WHERE a.rule_id=r.id
                    AND a.rule_version=r.version AND a.completed_at IS NOT NULL
                    AND (actor IS NULL OR a.actor_id=actor)
                    AND (TG_TABLE_NAME<>'tabular_ontology_mappings' OR a.mapping_id=(changed->>'id')::uuid)
                    AND (TG_TABLE_NAME<>'asset_materializations' OR a.materialization_id=(changed->>'id')::uuid))))
        LOOP
            PERFORM pg_advisory_xact_lock(hashtextextended(affected.project_id::text,1963));
            FOR target IN
                SELECT DISTINCT raw.target_kind,coalesce(i.asset_id,raw.target_id) AS target_id FROM (
                SELECT e.target_kind,e.target_id FROM lodge_private.access_input_evidence e
                WHERE e.rule_id=affected.id AND e.rule_version=affected.version
                  AND (affected.definition #> '{selector,asset_kinds}') ? e.target_kind
                UNION SELECT c.target_kind,c.target_id FROM public.access_requirement_contributions c
                    WHERE c.project_id=affected.project_id AND c.source_kind='rule' AND c.source_id=affected.id
                UNION SELECT c.target_kind,c.target_id FROM lodge_private.property_rule_contributions c
                    WHERE c.project_id=affected.project_id AND c.rule_id=affected.id
                UNION SELECT c.target_kind,c.target_id FROM lodge_private.operation_rule_contributions c
                    WHERE c.project_id=affected.project_id AND c.source_kind='rule' AND c.source_id=affected.id
                ) raw LEFT JOIN lodge_private.asset_access_instances i ON i.project_id=affected.project_id
                    AND i.asset_kind=raw.target_kind AND i.logical_asset_id=raw.target_id
            LOOP
                PERFORM lodge_private.hold_rule_access_record(affected.project_id,target.target_kind,target.target_id,affected.id);
                PERFORM lodge_private.enqueue_record(affected.tenant_id,affected.project_id,target.target_kind,target.target_id::text);
            END LOOP;
        END LOOP;
    END LOOP;
    RETURN NULL;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.invalidate_classification_approvals() FROM PUBLIC;
