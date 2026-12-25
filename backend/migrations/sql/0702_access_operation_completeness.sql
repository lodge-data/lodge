-- A missing applied row is not proof that a read or non-read effect is open.
CREATE FUNCTION lodge_private.assert_complete_access_operations(
    p_project uuid,p_kind text,p_asset uuid,p_properties text[] DEFAULT NULL
) RETURNS void LANGUAGE plpgsql STABLE SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE logical_id uuid;
BEGIN
    logical_id:=coalesce((SELECT logical_asset_id FROM lodge_private.asset_access_instances
        WHERE project_id=p_project AND asset_kind=p_kind AND asset_id=p_asset),p_asset);
    IF EXISTS(SELECT 1 FROM public.access_rules r WHERE r.project_id=p_project
        AND r.enabled AND r.kind='classification' AND r.applied_version<>r.version
        AND coalesce(r.definition->>'target','record')='record'
        AND (r.definition #> '{selector,asset_kinds}') ? p_kind
        AND (p_properties IS NULL OR coalesce(jsonb_array_length(r.definition->'properties'),0)=0
            OR EXISTS(SELECT 1 FROM jsonb_array_elements_text(r.definition->'properties') AS properties(value)
                WHERE CASE WHEN p_kind='datatable' THEN lower(properties.value) ELSE properties.value END=ANY(p_properties))))
       OR EXISTS(SELECT 1 FROM lodge_private.access_record_holds h
        LEFT JOIN public.access_rules r ON r.id=h.rule_id AND r.project_id=h.project_id
        WHERE h.project_id=p_project AND h.target_kind=p_kind AND h.target_id=logical_id
          AND (p_properties IS NULL OR r.id IS NULL
            OR coalesce(jsonb_array_length(r.definition->'properties'),0)=0
            OR EXISTS(SELECT 1 FROM jsonb_array_elements_text(r.definition->'properties') AS properties(value)
                WHERE CASE WHEN p_kind='datatable' THEN lower(properties.value) ELSE properties.value END=ANY(p_properties)))) THEN
        RAISE EXCEPTION 'Input access classification is still applying' USING ERRCODE='55000';
    END IF;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.assert_complete_access_operations(uuid,text,uuid,text[]) FROM PUBLIC;

CREATE FUNCTION lodge_assert_complete_access_operations(
    p_project uuid,p_kind text,p_asset uuid,p_properties text[] DEFAULT NULL
) RETURNS void LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path=pg_catalog,public,pg_temp AS $fn$
BEGIN
    PERFORM public.lodge_admitted_tuple_evidence(p_project,p_kind,p_asset,'read',p_properties);
    PERFORM lodge_private.assert_complete_access_operations(p_project,p_kind,p_asset,p_properties);
END
$fn$;
REVOKE ALL ON FUNCTION lodge_assert_complete_access_operations(uuid,text,uuid,text[]) FROM PUBLIC;
DO $grants$
BEGIN
    IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='lodge_app') THEN
        GRANT EXECUTE ON FUNCTION lodge_assert_complete_access_operations(uuid,text,uuid,text[]) TO lodge_app;
    END IF;
END
$grants$;

CREATE OR REPLACE FUNCTION lodge_private.copy_access_operations(p_project uuid,p_kind text,p_source uuid,p_target uuid)
RETURNS void LANGUAGE plpgsql SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE source_logical uuid; target_logical uuid;
BEGIN
    IF NOT EXISTS(SELECT 1 FROM lodge_private.history_source_state(p_kind,p_source) WHERE project_id=p_project)
       OR NOT EXISTS(SELECT 1 FROM lodge_private.history_source_state(p_kind,p_target) WHERE project_id=p_project) THEN
        RAISE EXCEPTION 'copy source or target is unavailable' USING ERRCODE='42501';
    END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended(p_project::text,1963));
    PERFORM lodge_private.assert_complete_access_operations(p_project,p_kind,p_source,NULL);
    source_logical:=lodge_private.logical_access_target(p_project,p_kind,p_source);
    target_logical:=lodge_private.logical_access_target(p_project,p_kind,p_target);
    IF source_logical=target_logical THEN RETURN; END IF;
    INSERT INTO lodge_private.operation_rule_contributions(project_id,target_kind,target_id,
        operation,property_name,source_kind,source_id,tuple_id)
    SELECT p_project,p_kind,target_logical,operation,property_name,'copy',p_source,
        public.lodge_combine_access_tuples(p_project,array_agg(tuple_id))
    FROM lodge_private.operation_rule_contributions
    WHERE project_id=p_project AND target_kind=p_kind AND target_id=source_logical
    GROUP BY operation,property_name
    ON CONFLICT(project_id,target_kind,target_id,operation,property_name,source_kind,source_id)
    DO UPDATE SET tuple_id=public.lodge_combine_access_tuples(p_project,
        ARRAY[operation_rule_contributions.tuple_id,EXCLUDED.tuple_id]);
END
$fn$;
