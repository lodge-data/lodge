CREATE OR REPLACE FUNCTION lodge_private.pipeline_snapshot_asset_evidence(p_project uuid,p_sources jsonb)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE source jsonb; selected text[]; reads uuid[]:='{}'; exports uuid[]:='{}'; source_reads uuid[];
    input_kind text; source_id uuid; logical_id uuid; ontology boolean:=false;
BEGIN
    IF current_setting('lodge.principal_kind',true) IS DISTINCT FROM 'user'
        OR NOT lodge_private.transfer_principal_current(p_project)
        OR NOT EXISTS(SELECT 1 FROM public.projects p WHERE p.id=p_project
            AND p.tenant_id::text=current_setting('lodge.tenant_id',true))
        OR jsonb_typeof(p_sources) IS DISTINCT FROM 'array' THEN
        RAISE EXCEPTION 'Current pipeline source reader required' USING ERRCODE='42501';
    END IF;
    FOR source IN SELECT value FROM jsonb_array_elements(p_sources) LOOP
        input_kind:=source->>'asset_kind'; source_id:=(source->>'asset_id')::uuid;
        ontology:=ontology OR input_kind IN ('entity','relationship');
        selected:=CASE WHEN source->'properties'='null'::jsonb OR NOT source ? 'properties' THEN NULL
            ELSE ARRAY(SELECT jsonb_array_elements_text(source->'properties')) END;
        IF input_kind='datatable' AND selected IS NOT NULL THEN
            selected:=ARRAY(SELECT lower(name) FROM unnest(selected) name);
        END IF;
        PERFORM lodge_private.assert_complete_access_operations(p_project,input_kind,source_id,selected);
        IF input_kind='document' AND selected IS NULL THEN
            SELECT coalesce(array_agg(id),'{}') INTO source_reads
                FROM public.lodge_admitted_document_payload_evidence(p_project,source_id,'read') id;
        ELSE
            SELECT coalesce(array_agg(id),'{}') INTO source_reads
                FROM public.lodge_admitted_tuple_evidence(p_project,input_kind,source_id,'read',selected) id;
        END IF;
        reads:=reads||source_reads;
        logical_id:=lodge_private.logical_access_target(p_project,input_kind,source_id);
        exports:=exports||ARRAY(SELECT tuple_id FROM lodge_private.operation_rule_contributions
            WHERE project_id=p_project AND target_kind=input_kind AND target_id=logical_id
                AND operation='export' AND (property_name='' OR selected IS NULL OR property_name=ANY(selected)));
    END LOOP;
    RETURN jsonb_build_object('read_tuples',reads,'export_tuples',exports,'ontology',ontology);
END
$fn$;

-- Additional helpers are installed before replacing the public entry points.
