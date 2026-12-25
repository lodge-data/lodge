-- Withdrawing input approval or its current authority closes the affected
-- records in the writer's transaction, before asynchronous reevaluation.
--
-- Each rule's records are held with one statement, and every record's refresh
-- is queued once after all the rules have held it. The loop reads only the
-- keys selected below, so an update that keeps them (superseding a mapping,
-- revoking an approval) runs one pass for OLD and NEW instead of two.
CREATE OR REPLACE FUNCTION lodge_private.invalidate_classification_approvals() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE changed record; affected record; queued jsonb := '[]'::jsonb;
BEGIN
    IF TG_OP='INSERT' THEN RETURN NULL; END IF;
    IF TG_TABLE_NAME='access_input_approvals' AND TG_OP='UPDATE'
       AND (to_jsonb(NEW)->'revoked_at') IS NOT DISTINCT FROM (to_jsonb(OLD)->'revoked_at') THEN RETURN NULL; END IF;
    FOR changed IN
        SELECT DISTINCT
            nullif(row_data->>'project_id','')::uuid AS project,
            nullif(row_data->>'tenant_id','')::uuid AS tenant,
            nullif(CASE WHEN TG_TABLE_NAME='users' THEN row_data->>'id'
                ELSE row_data->>'user_id' END,'')::uuid AS actor,
            CASE WHEN TG_TABLE_NAME='access_input_approvals'
                THEN (row_data->>'rule_id')::uuid END AS selected_rule,
            row_data->>'id' AS source_id
        FROM (SELECT to_jsonb(OLD) AS row_data
              UNION ALL SELECT to_jsonb(NEW) WHERE TG_OP='UPDATE') changed_rows
    LOOP
        FOR affected IN
            SELECT r.id,r.project_id,r.tenant_id,r.version,r.definition FROM public.access_rules r
            WHERE r.enabled AND r.kind='classification'
              AND coalesce(r.definition->>'target','record')='record'
              AND (changed.project IS NULL OR r.project_id=changed.project)
              AND (changed.tenant IS NULL OR r.tenant_id=changed.tenant)
              AND (jsonb_array_length(coalesce(r.definition #> '{selector,conditions}','[]'::jsonb))>0
                  OR jsonb_path_exists(r.definition,'$.** ? (@.source == "field" || @.source == "identifier" || @.source == "related")'))
              AND (r.id=changed.selected_rule OR (changed.selected_rule IS NULL AND EXISTS (
                  SELECT 1 FROM public.access_input_approvals a WHERE a.rule_id=r.id
                    AND a.rule_version=r.version AND a.completed_at IS NOT NULL
                    AND (changed.actor IS NULL OR a.actor_id=changed.actor)
                    AND (TG_TABLE_NAME<>'tabular_ontology_mappings' OR a.mapping_id=changed.source_id::uuid)
                    AND (TG_TABLE_NAME<>'asset_materializations' OR a.materialization_id=changed.source_id::uuid))))
        LOOP
            PERFORM pg_advisory_xact_lock(hashtextextended(affected.project_id::text,1963));
            WITH targets AS (
                SELECT DISTINCT raw.target_kind,coalesce(i.asset_id,raw.target_id) AS target_id FROM (
                SELECT e.target_kind,e.target_id FROM lodge_private.access_input_evidence e
                WHERE e.rule_id=affected.id AND e.rule_version=affected.version
                  AND (affected.definition #> '{selector,asset_kinds}') ? e.target_kind
                UNION ALL SELECT c.target_kind,c.target_id FROM public.access_requirement_contributions c
                    WHERE c.project_id=affected.project_id AND c.source_kind='rule' AND c.source_id=affected.id
                UNION ALL SELECT c.target_kind,c.target_id FROM lodge_private.property_rule_contributions c
                    WHERE c.project_id=affected.project_id AND c.rule_id=affected.id
                UNION ALL SELECT c.target_kind,c.target_id FROM lodge_private.operation_rule_contributions c
                    WHERE c.project_id=affected.project_id AND c.source_kind='rule' AND c.source_id=affected.id
                ) raw LEFT JOIN lodge_private.asset_access_instances i ON i.project_id=affected.project_id
                    AND i.asset_kind=raw.target_kind AND i.logical_asset_id=raw.target_id
            ), held AS (
                -- The rows hold_rule_access_record writes: only kinds the rule selects.
                INSERT INTO lodge_private.access_record_holds
                    (project_id,target_kind,target_id,rule_id,instance_id,operations)
                SELECT affected.project_id,t.target_kind,
                    lodge_private.logical_access_target(affected.project_id,t.target_kind,t.target_id),
                    affected.id,t.target_id,
                    ARRAY(SELECT jsonb_array_elements_text(coalesce(affected.definition->'operations',
                        '["read","write","export","embed","agent","aggregate"]'::jsonb)))
                FROM targets t
                WHERE (affected.definition #> '{selector,asset_kinds}') ? t.target_kind
                ON CONFLICT(project_id,target_kind,target_id,source_kind,rule_id,instance_id)
                    DO UPDATE SET operations=EXCLUDED.operations
                    WHERE access_record_holds.operations IS DISTINCT FROM EXCLUDED.operations
            )
            SELECT queued || coalesce(jsonb_agg(jsonb_build_object(
                'tenant_id',affected.tenant_id,'project_id',affected.project_id,
                'kind',t.target_kind,'id',t.target_id::text)),'[]'::jsonb)
            INTO queued FROM targets t;
        END LOOP;
    END LOOP;
    -- The rows enqueue_record writes: one queued refresh per record.
    INSERT INTO public.access_work(tenant_id,project_id,kind,asset_kind,target_id)
    SELECT DISTINCT ON (q->>'project_id',q->>'kind',q->>'id')
        (q->>'tenant_id')::uuid,(q->>'project_id')::uuid,'record',q->>'kind',q->>'id'
    FROM jsonb_array_elements(queued) q
    ON CONFLICT (project_id,asset_kind,target_id) WHERE kind='record' AND status='queued'
    DO UPDATE SET payload=access_work.payload - 'expand';
    RETURN NULL;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.invalidate_classification_approvals() FROM PUBLIC;
