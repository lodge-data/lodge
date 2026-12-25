-- One bounded source of identifier facts is shared by classification, review,
-- and the statement guard. Branch copies inherit Main evidence and their own
-- claims; sibling branch claims cannot alter their authorization inputs.
CREATE FUNCTION lodge_private.access_identifier_values(p_project uuid,p_entities uuid[],
    p_exclude uuid[] DEFAULT ARRAY[]::uuid[],p_old jsonb DEFAULT '[]'::jsonb,
    p_branch uuid DEFAULT NULL,p_override boolean DEFAULT false)
RETURNS TABLE(entity_id uuid,namespace_id uuid,normalized_value text)
LANGUAGE sql STABLE SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
    WITH selected AS (
        SELECT e.id,e.project_id,e.tenant_id,e.project_branch_id,
            coalesce(i.logical_asset_id,e.id) AS logical_id,
            CASE WHEN p_override THEN p_branch WHEN %MAIN_ENTITY% THEN NULL
                ELSE e.project_branch_id END AS evaluation_branch
        FROM public.entities e JOIN public.projects p ON p.id=e.project_id
        LEFT JOIN lodge_private.asset_access_instances i ON i.project_id=e.project_id
            AND i.asset_kind='entity' AND i.asset_id=e.id
        WHERE e.project_id=p_project AND e.id=ANY(p_entities)
            AND e.tenant_id IS NOT DISTINCT FROM p.tenant_id
    )
    SELECT DISTINCT e.id,c.namespace_id,c.normalized_value FROM selected e
    JOIN LATERAL (
        SELECT c.* FROM public.entity_identifier_claims c WHERE c.project_id=e.project_id
            AND c.entity_id=ANY(ARRAY[e.id,e.logical_id]) AND c.id<>ALL(p_exclude)
        UNION ALL
        SELECT c.* FROM jsonb_populate_recordset(NULL::public.entity_identifier_claims,p_old) c
            WHERE c.project_id=e.project_id AND c.entity_id=ANY(ARRAY[e.id,e.logical_id])
    ) c ON c.tenant_id IS NOT DISTINCT FROM e.tenant_id
        AND (%MAIN_CLAIM% OR c.project_branch_id=e.evaluation_branch)
    WHERE c.revoked_at IS NULL AND c.validation_status='valid'
$fn$;
REVOKE ALL ON FUNCTION lodge_private.access_identifier_values(uuid,uuid[],uuid[],jsonb,uuid,boolean) FROM PUBLIC;

CREATE FUNCTION lodge_private.identifier_input_facts(p_project uuid,p_entity uuid,p_rule jsonb)
RETURNS jsonb LANGUAGE sql STABLE SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT coalesce(jsonb_object_agg(namespace_id::text,values),'{}'::jsonb) FROM (
        SELECT c.namespace_id,jsonb_agg(DISTINCT c.normalized_value ORDER BY c.normalized_value) AS values
        FROM lodge_private.access_identifier_values(p_project,ARRAY[p_entity]) c
        WHERE c.namespace_id IN (SELECT (v #>> '{}')::uuid FROM jsonb_path_query(p_rule,
              '$.** ? (@.source == "identifier").namespace_id') v)
        GROUP BY c.namespace_id
    ) evidence
$fn$;
REVOKE ALL ON FUNCTION lodge_private.identifier_input_facts(uuid,uuid,jsonb) FROM PUBLIC;

-- Reviewing one physical row pins every distinct identity view it inherits.
-- Equal views are folded so creating an empty branch does not invalidate review.
CREATE FUNCTION lodge_private.identifier_input_contexts(p_project uuid,p_entity uuid,p_rule jsonb)
RETURNS jsonb LANGUAGE sql STABLE SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT coalesce(jsonb_agg(DISTINCT facts ORDER BY facts),'[]'::jsonb) FROM (
        SELECT coalesce((SELECT jsonb_object_agg(namespace_id::text,values) FROM (
            SELECT c.namespace_id,jsonb_agg(DISTINCT c.normalized_value ORDER BY c.normalized_value) AS values
            FROM lodge_private.access_identifier_values(p_project,ARRAY[p_entity],ARRAY[]::uuid[],'[]'::jsonb,scope,true) c
            WHERE c.namespace_id IN (SELECT (v #>> '{}')::uuid FROM jsonb_path_query(p_rule,
                '$.** ? (@.source == "identifier").namespace_id') v)
            GROUP BY c.namespace_id
        ) namespaces),'{}'::jsonb) AS facts
        FROM lodge_private.access_evaluation_contexts(p_project,'entity',p_entity) scope
    ) contexts
$fn$;
REVOKE ALL ON FUNCTION lodge_private.identifier_input_contexts(uuid,uuid,jsonb) FROM PUBLIC;

CREATE FUNCTION lodge_private.guard_identifier_input_statement() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE changes_sql text; excluded uuid[]:=ARRAY[]::uuid[]; previous jsonb:='[]'::jsonb;
    changed record; denied boolean;
BEGIN
    IF NOT EXISTS(SELECT 1 FROM public.access_rules WHERE enabled AND kind='classification'
        AND jsonb_path_exists(definition,'$.** ? (@.source == "identifier")')) THEN RETURN NULL; END IF;
    IF TG_OP='UPDATE' THEN
        changes_sql:='SELECT to_jsonb(o) AS before,to_jsonb(n) AS after FROM lodge_old_identifiers o JOIN lodge_new_identifiers n USING(id)';
    ELSIF TG_OP='INSERT' THEN
        changes_sql:='SELECT NULL::jsonb AS before,to_jsonb(n) AS after FROM lodge_new_identifiers n';
    ELSE
        changes_sql:='SELECT to_jsonb(o) AS before,NULL::jsonb AS after FROM lodge_old_identifiers o';
    END IF;
    IF TG_OP IN ('INSERT','UPDATE') THEN
        SELECT coalesce(array_agg(id),ARRAY[]::uuid[]) INTO excluded FROM lodge_new_identifiers;
    END IF;
    IF TG_OP IN ('UPDATE','DELETE') THEN
        SELECT coalesce(jsonb_agg(to_jsonb(o)),'[]'::jsonb) INTO previous FROM lodge_old_identifiers o;
    END IF;
    FOR changed IN EXECUTE format($query$
        WITH changes AS MATERIALIZED (%s), watched AS MATERIALIZED (
            SELECT DISTINCT e.project_id,p.tenant_id,e.id AS entity_id,
                (input->>'entity_id')::uuid AS source_entity_id,
                (input->>'namespace_id')::uuid AS namespace_id,r.id AS rule_id,r.version AS rule_version,
                CASE WHEN %MAIN_INPUT% THEN CASE WHEN %MAIN_ENTITY% THEN NULL ELSE e.project_branch_id END
                    ELSE (input->>'project_branch_id')::uuid END AS evaluation_branch,
                lodge_private.grant_input_semantic('entity',to_jsonb(e)) ||
                    jsonb_build_object('asset_kind','entity') AS semantic_row
            FROM changes CROSS JOIN LATERAL(VALUES(before),(after)) inputs(input)
            JOIN LATERAL (
                SELECT (input->>'entity_id')::uuid AS id
                UNION SELECT family.asset_id FROM lodge_private.asset_access_instances family
                WHERE family.project_id=(input->>'project_id')::uuid AND family.asset_kind='entity'
                    AND family.logical_asset_id=coalesce((SELECT source.logical_asset_id
                        FROM lodge_private.asset_access_instances source
                        WHERE source.project_id=family.project_id AND source.asset_kind='entity'
                            AND source.asset_id=(input->>'entity_id')::uuid),(input->>'entity_id')::uuid)
            ) affected ON true
            JOIN public.entities e ON e.id=affected.id AND e.project_id=(input->>'project_id')::uuid
            JOIN public.projects p ON p.id=e.project_id AND e.tenant_id IS NOT DISTINCT FROM p.tenant_id
            JOIN public.access_rules r ON r.project_id=e.project_id AND r.enabled AND r.kind='classification'
                AND coalesce(r.definition->>'target','record')='record'
                AND (r.definition #> '{selector,asset_kinds}') ? 'entity'
                AND (jsonb_array_length(coalesce(r.definition #> '{selector,entity_types}','[]'::jsonb))=0
                    OR (r.definition #> '{selector,entity_types}') ? e.entity_type)
                AND jsonb_path_exists(r.definition,'$.** ? (@.source == "identifier" && @.namespace_id == $ns)',
                    jsonb_build_object('ns',input->>'namespace_id'))
            WHERE input IS NOT NULL AND (%MAIN_INPUT% OR
                (NOT (%MAIN_ENTITY%) AND e.project_branch_id=(input->>'project_branch_id')::uuid)
                OR ((%MAIN_ENTITY%) AND NOT EXISTS(SELECT 1 FROM public.project_branch_changes change
                    WHERE change.project_id=e.project_id AND change.branch_id=(input->>'project_branch_id')::uuid
                        AND change.resource_kind='entity' AND change.logical_resource_id=e.id)))
        )
        SELECT w.* FROM watched w WHERE ARRAY(
            SELECT c.normalized_value FROM lodge_private.access_identifier_values(
                w.project_id,ARRAY[w.entity_id],$1,$2,w.evaluation_branch,true) c
            WHERE c.namespace_id=w.namespace_id ORDER BY c.normalized_value
        ) IS DISTINCT FROM ARRAY(
            SELECT c.normalized_value FROM lodge_private.access_identifier_values(
                w.project_id,ARRAY[w.entity_id],ARRAY[]::uuid[],'[]'::jsonb,w.evaluation_branch,true) c
            WHERE c.namespace_id=w.namespace_id ORDER BY c.normalized_value
        )
    $query$,changes_sql) USING excluded,previous
    LOOP
        PERFORM pg_advisory_xact_lock(hashtextextended(changed.project_id::text,1963));
        IF NOT coalesce(public.lodge_access_admin_write_allowed(changed.project_id,'classification_inputs',
            'entity:'||changed.source_entity_id),false) THEN
            EXECUTE format($proof$
                SELECT EXISTS(SELECT 1 FROM (%s) changes
                    CROSS JOIN LATERAL(VALUES(before),(after)) inputs(input)
                    WHERE (input->>'project_id')::uuid=$1 AND (input->>'entity_id')::uuid=$2
                      AND (input->>'namespace_id')::uuid=$3
                      AND NOT coalesce(lodge_private.grant_input_write_allowed($1,'entity',
                          input || jsonb_build_object('id',$2,'source_mapping_id',input #>> '{metadata_json,mapping_id}'),
                          'classification_inputs',$4),false))
            $proof$,changes_sql) INTO denied USING changed.project_id,changed.source_entity_id,changed.namespace_id,changed.rule_id;
            IF denied THEN
                RAISE EXCEPTION 'Changing access identity evidence requires current classification authority or an approved source'
                    USING ERRCODE='42501';
            END IF;
        END IF;
        PERFORM lodge_private.attest_guarded_access_inputs(changed.rule_id,changed.rule_version,
            'entity',jsonb_build_array(changed.semantic_row));
        PERFORM lodge_private.hold_rule_access_record(changed.project_id,'entity',changed.entity_id,changed.rule_id);
        PERFORM lodge_private.enqueue_record(changed.tenant_id,changed.project_id,'entity',changed.entity_id::text);
    END LOOP;
    RETURN NULL;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.guard_identifier_input_statement() FROM PUBLIC;

CREATE TRIGGER lodge_access_identifier_insert AFTER INSERT ON entity_identifier_claims
    REFERENCING NEW TABLE AS lodge_new_identifiers FOR EACH STATEMENT
    EXECUTE FUNCTION lodge_private.guard_identifier_input_statement();
CREATE TRIGGER lodge_access_identifier_update AFTER UPDATE ON entity_identifier_claims
    REFERENCING OLD TABLE AS lodge_old_identifiers NEW TABLE AS lodge_new_identifiers FOR EACH STATEMENT
    EXECUTE FUNCTION lodge_private.guard_identifier_input_statement();
CREATE TRIGGER lodge_access_identifier_delete AFTER DELETE ON entity_identifier_claims
    REFERENCING OLD TABLE AS lodge_old_identifiers FOR EACH STATEMENT
    EXECUTE FUNCTION lodge_private.guard_identifier_input_statement();
