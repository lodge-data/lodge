-- Bind an action-produced table to the access requirements of its inputs.
CREATE FUNCTION lodge_action_table_context(p_run uuid, p_table uuid)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE r public.ontology_operation_runs; t public.data_tables; stored text; stored_hash text; graph jsonb;
    source jsonb; sources jsonb; reads uuid[]:='{}'; exports uuid[]:='{}';
    source_id uuid; input_kind text; logical_id uuid; selected text[];
BEGIN
    SELECT * INTO r FROM public.ontology_operation_runs WHERE id=p_run FOR UPDATE;
    SELECT * INTO t FROM public.data_tables WHERE id=p_table FOR UPDATE;
    IF r.id IS NULL OR t.id IS NULL OR r.status <> 'executing'
        OR t.project_id IS DISTINCT FROM r.project_id OR t.tenant_id IS DISTINCT FROM r.tenant_id
        OR t.project_branch_id IS DISTINCT FROM r.project_branch_id
        OR t.producer_kind IS DISTINCT FROM 'operation_function'
        OR t.producer_ref IS DISTINCT FROM r.id::text OR t.created_at < r.created_at
        OR current_setting('lodge.principal_kind',true) IS DISTINCT FROM 'user'
        OR current_setting('lodge.principal_id',true) IS DISTINCT FROM
           coalesce(r.approved_by,r.executed_by,r.proposed_by)::text
        OR nullif(current_setting('lodge.tenant_id',true),'') IS DISTINCT FROM r.tenant_id::text
        OR NOT lodge_private.transfer_principal_current(r.project_id) THEN
        RAISE EXCEPTION 'Current action table writer required' USING ERRCODE='42501';
    END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended(r.project_id::text,1963));
    sources:=jsonb_build_array(
        jsonb_build_object('asset_kind','ontology_operation','asset_id',r.id),
        jsonb_build_object('asset_kind','entity','asset_id',r.target_entity_id));
    SELECT snapshot,sha256 INTO stored,stored_hash FROM public.ontology_operation_input_snapshots
        WHERE operation_run_id=r.id AND project_id=r.project_id
            AND tenant_id IS NOT DISTINCT FROM r.tenant_id
            AND project_branch_id IS NOT DISTINCT FROM r.project_branch_id;
    IF stored IS NULL AND EXISTS(SELECT 1 FROM public.ontology_operation_type_definitions d
        WHERE d.id=r.operation_type_id AND d.adapter_config->'graph_snapshot' IS NOT NULL
            AND d.adapter_config->'graph_snapshot'<>'null'::jsonb) THEN
        RAISE EXCEPTION 'Action input evidence is unavailable' USING ERRCODE='42501';
    END IF;
    IF stored IS NOT NULL THEN
        graph:=stored::jsonb;
        IF encode(public.digest(convert_to(stored,'UTF8'),'sha256'),'hex') IS DISTINCT FROM stored_hash
            OR graph->>'root_entity_id' IS DISTINCT FROM r.target_entity_id::text
            OR jsonb_typeof(graph->'entities') IS DISTINCT FROM 'array'
            OR jsonb_typeof(graph->'relationships') IS DISTINCT FROM 'array' THEN
            RAISE EXCEPTION 'Action input evidence is unavailable' USING ERRCODE='42501';
        END IF;
        FOR source IN SELECT value FROM jsonb_array_elements(graph->'entities') LOOP
            sources:=sources||jsonb_build_array(jsonb_build_object('asset_kind','entity','asset_id',source->>'id'));
        END LOOP;
        FOR source IN SELECT value FROM jsonb_array_elements(graph->'relationships') LOOP
            sources:=sources||jsonb_build_array(jsonb_build_object('asset_kind','relationship','asset_id',source->>'id'));
        END LOOP;
        IF NOT graph ? 'timeseries_sources' AND EXISTS(
            SELECT 1 FROM jsonb_array_elements(graph->'entities') e WHERE e ? 'timeseries_snapshot'
        ) THEN
            RAISE EXCEPTION 'Action temporal source evidence is unavailable' USING ERRCODE='42501';
        END IF;
        IF graph ? 'timeseries_sources' THEN
            IF jsonb_typeof(graph->'timeseries_sources') IS DISTINCT FROM 'array' THEN
                RAISE EXCEPTION 'Action temporal source evidence is unavailable' USING ERRCODE='42501';
            END IF;
            FOR source IN SELECT value FROM jsonb_array_elements(graph->'timeseries_sources') LOOP
                IF jsonb_typeof(source->'columns') IS DISTINCT FROM 'array' THEN
                    RAISE EXCEPTION 'Action temporal source evidence is unavailable' USING ERRCODE='42501';
                END IF;
                sources:=sources||jsonb_build_array(
                    jsonb_build_object('asset_kind','datatable','asset_id',source->>'datatable_id',
                        'properties',source->'columns'),
                    jsonb_build_object('asset_kind','tabular_ontology_mapping','asset_id',source->>'mapping_id'));
            END LOOP;
        END IF;
    END IF;
    FOR source IN SELECT value FROM jsonb_array_elements(sources) LOOP
        input_kind:=source->>'asset_kind'; source_id:=(source->>'asset_id')::uuid;
        selected:=CASE WHEN source ? 'properties' THEN ARRAY(
            SELECT lower(value) FROM jsonb_array_elements_text(source->'properties')) ELSE NULL END;
        IF input_kind='datatable' AND EXISTS(SELECT 1 FROM public.data_tables d
            WHERE d.id=source_id AND (coalesce(d.row_authentication_required,false) OR
                CASE WHEN jsonb_typeof(d.columns::jsonb)='array' THEN EXISTS(
                    SELECT 1 FROM jsonb_array_elements(d.columns::jsonb) c
                    WHERE lower(c->>'name') IN ('__lodge_access_sources','__lodge_access_tuple')
                ) ELSE true END)) THEN
            RAISE EXCEPTION 'Action temporal source evidence is unavailable' USING ERRCODE='42501';
        END IF;
        PERFORM lodge_private.assert_complete_access_operations(r.project_id,input_kind,source_id,selected);
        reads:=reads||ARRAY(SELECT id FROM public.lodge_admitted_tuple_evidence(
            r.project_id,input_kind,source_id,'read',selected) id);
        logical_id:=lodge_private.logical_access_target(r.project_id,input_kind,source_id);
        exports:=exports||ARRAY(SELECT tuple_id FROM lodge_private.operation_rule_contributions
            WHERE project_id=r.project_id AND target_kind=input_kind AND target_id=logical_id
                AND operation='export' AND (property_name='' OR selected IS NULL
                    OR property_name=ANY(selected)));
    END LOOP;
    RETURN jsonb_build_object('project',r.project_id,'run',r.id,'table',t.id,
        'actor',current_setting('lodge.principal_id',true),'tenant',r.tenant_id,
        'transaction',pg_current_xact_id()::text,'backend',pg_backend_pid(),
        'read_tuple',public.lodge_combine_access_tuples(r.project_id,reads),
        'export_tuple',public.lodge_combine_access_tuples(r.project_id,exports));
END
$fn$;

CREATE FUNCTION lodge_protect_action_table(p_payload text,p_signature text)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE claim jsonb; current_claim jsonb; target uuid; project uuid; tenant uuid; run_id uuid;
BEGIN
    claim:=lodge_private.verify_auth_assertion(p_payload,p_signature,'lodge-db:action-table');
    project:=(claim->>'project')::uuid; tenant:=(claim->>'tenant')::uuid;
    run_id:=(claim->>'run')::uuid; target:=(claim->>'table')::uuid;
    current_claim:=public.lodge_action_table_context(run_id,target);
    IF claim - ARRAY['aud','exp','iat','v','nonce'] IS DISTINCT FROM current_claim THEN
        RAISE EXCEPTION 'Exact signed action table evidence required' USING ERRCODE='42501';
    END IF;
    PERFORM public.lodge_admitted_tuple_evidence(project,'datatable',target,'write',NULL);
    target:=lodge_private.logical_access_target(project,'datatable',target);
    IF claim->>'read_tuple' IS NOT NULL THEN
        INSERT INTO public.access_requirement_contributions(tenant_id,project_id,target_kind,target_id,
            source_kind,source_id,tuple_id) VALUES(tenant,project,'datatable',target,
            'direct',run_id,(claim->>'read_tuple')::uuid) ON CONFLICT DO NOTHING;
        PERFORM public.lodge_recompute_access_requirement(project,'datatable',target);
    END IF;
    IF claim->>'export_tuple' IS NOT NULL THEN
        INSERT INTO lodge_private.operation_rule_contributions(project_id,target_kind,target_id,
            operation,property_name,source_kind,source_id,tuple_id)
        VALUES(project,'datatable',target,'export','','copy',run_id,(claim->>'export_tuple')::uuid)
            ON CONFLICT DO NOTHING;
    END IF;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_action_table_context(uuid,uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_protect_action_table(text,text) FROM PUBLIC;
DO $grants$
DECLARE role_name text;
BEGIN
    FOR role_name IN SELECT rolname FROM pg_roles WHERE rolname IN ('lodge_app','lodge_worker') LOOP
        EXECUTE format('GRANT EXECUTE ON FUNCTION lodge_action_table_context(uuid,uuid), lodge_protect_action_table(text,text) TO %I',role_name);
    END LOOP;
END
$grants$;
