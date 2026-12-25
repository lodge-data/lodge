-- Saved pipeline values retain their read and export requirements independently.
-- Only the signed renderer can publish evidence; runtime JSON cannot weaken it.
CREATE TABLE lodge_private.pipeline_snapshot_evidence (
    id uuid PRIMARY KEY DEFAULT public.gen_random_uuid(),
    project_id uuid NOT NULL,
    tenant_id uuid NOT NULL,
    run_id uuid NOT NULL,
    node_id uuid NOT NULL,
    actor_id uuid NOT NULL,
    purpose text NOT NULL CHECK(purpose IN ('input','output','effect')),
    digest text NOT NULL CHECK(length(digest)=64),
    source_manifest jsonb NOT NULL,
    read_tuple uuid,
    export_tuple uuid,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX ix_pipeline_snapshots_project ON lodge_private.pipeline_snapshot_evidence(project_id);
CREATE INDEX ix_pipeline_snapshots_run ON lodge_private.pipeline_snapshot_evidence(run_id);
CREATE INDEX ix_pipeline_snapshots_node ON lodge_private.pipeline_snapshot_evidence(node_id,purpose,created_at);
ALTER TABLE lodge_private.pipeline_snapshot_evidence ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON lodge_private.pipeline_snapshot_evidence FROM PUBLIC;

CREATE FUNCTION lodge_private.pipeline_snapshot_admit(p_project uuid,p_run uuid,p_node uuid,
    p_receipt uuid,p_digest text,p_operation text) RETURNS lodge_private.pipeline_snapshot_evidence
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE saved lodge_private.pipeline_snapshot_evidence;
BEGIN
    SELECT * INTO saved FROM lodge_private.pipeline_snapshot_evidence WHERE id=p_receipt;
    IF p_operation IS NULL OR p_operation NOT IN ('read','export') OR saved.id IS NULL
        OR saved.project_id IS DISTINCT FROM p_project OR saved.run_id IS DISTINCT FROM p_run OR saved.node_id IS DISTINCT FROM p_node
        OR saved.digest IS DISTINCT FROM p_digest
        OR saved.tenant_id::text IS DISTINCT FROM nullif(current_setting('lodge.tenant_id',true),'')
        OR NOT lodge_private.transfer_principal_current(p_project)
        OR EXISTS(SELECT 1 FROM unnest(ARRAY[saved.read_tuple,
            CASE WHEN p_operation='export' THEN saved.export_tuple END]) required
            WHERE required IS NOT NULL AND NOT EXISTS(SELECT 1 FROM public.principal_visible_tuples v
                WHERE v.project_id=p_project AND v.tuple_id=required
                    AND v.principal_kind=current_setting('lodge.principal_kind',true)
                    AND v.principal_id=current_setting('lodge.principal_id',true))) THEN
        RAISE EXCEPTION 'The saved pipeline content is not available for this operation' USING ERRCODE='42501';
    END IF;
    RETURN saved;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.pipeline_snapshot_admit(uuid,uuid,uuid,uuid,text,text) FROM PUBLIC;

CREATE FUNCTION lodge_pipeline_snapshot_source_evidence(p_project uuid,p_sources jsonb)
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
        IF input_kind='document' THEN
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
REVOKE ALL ON FUNCTION lodge_pipeline_snapshot_source_evidence(uuid,jsonb) FROM PUBLIC;

CREATE FUNCTION lodge_pipeline_snapshot_context(p_project uuid,p_run uuid,p_node uuid,p_manifest text)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE manifest jsonb:=p_manifest::jsonb; evidence jsonb; parent jsonb; saved lodge_private.pipeline_snapshot_evidence;
    reads uuid[]:='{}'; exports uuid[]:='{}'; project_tenant uuid; ontology boolean:=false;
BEGIN
    SELECT p.tenant_id INTO project_tenant FROM public.projects p
        JOIN public.managed_pipeline_runs r ON r.project_id=p.id AND r.id=p_run
        JOIN public.managed_pipeline_run_nodes n ON n.run_id=r.id AND n.id=p_node
        WHERE p.id=p_project AND n.project_id=p.id AND n.tenant_id=p.tenant_id
            AND r.tenant_id=p.tenant_id;
    IF project_tenant IS NULL OR project_tenant::text IS DISTINCT FROM nullif(current_setting('lodge.tenant_id',true),'')
        OR current_setting('lodge.principal_kind',true) IS DISTINCT FROM 'user'
        OR NOT lodge_private.transfer_principal_current(p_project)
        OR manifest->>'purpose' NOT IN ('input','output','effect') OR length(manifest->>'digest')<>64
        OR jsonb_typeof(manifest->'sources') IS DISTINCT FROM 'array'
        OR jsonb_typeof(manifest->'parents') IS DISTINCT FROM 'array' THEN
        RAISE EXCEPTION 'Current pipeline snapshot reader required' USING ERRCODE='42501';
    END IF;
    evidence:=public.lodge_pipeline_snapshot_source_evidence(p_project,manifest->'sources');
    reads:=ARRAY(SELECT value::uuid FROM jsonb_array_elements_text(evidence->'read_tuples'));
    exports:=ARRAY(SELECT value::uuid FROM jsonb_array_elements_text(evidence->'export_tuples'));
    ontology:=(evidence->>'ontology')::boolean;
    FOR parent IN SELECT value FROM jsonb_array_elements(manifest->'parents') LOOP
        saved:=lodge_private.pipeline_snapshot_admit(p_project,(parent->>'run_id')::uuid,(parent->>'node_id')::uuid,
            (parent->>'receipt_id')::uuid,parent->>'digest','read');
        reads:=array_append(reads,saved.read_tuple); exports:=array_append(exports,saved.export_tuple);
        ontology:=ontology OR coalesce((saved.source_manifest->>'ontology')::boolean,false);
    END LOOP;
    -- Authenticated selected-table batches carry row and column operation floors.
    reads:=reads||ARRAY(SELECT value::uuid FROM jsonb_array_elements_text(coalesce(manifest->'table_read_tuples','[]')));
    exports:=exports||ARRAY(SELECT value::uuid FROM jsonb_array_elements_text(coalesce(manifest->'table_export_tuples','[]')));
    IF EXISTS(SELECT 1 FROM unnest(reads||exports) required WHERE required IS NOT NULL AND NOT EXISTS(
        SELECT 1 FROM public.access_tuples t WHERE t.id=required AND t.project_id=p_project))
        OR EXISTS(SELECT 1 FROM unnest(reads) required WHERE required IS NOT NULL AND NOT EXISTS(
            SELECT 1 FROM public.principal_visible_tuples v WHERE v.project_id=p_project AND v.tuple_id=required
                AND v.principal_kind=current_setting('lodge.principal_kind',true)
                AND v.principal_id=current_setting('lodge.principal_id',true))) THEN
        RAISE EXCEPTION 'Current selected pipeline reader required' USING ERRCODE='42501';
    END IF;
    RETURN jsonb_build_object('project',p_project,'run',p_run,'node',p_node,
        'actor',current_setting('lodge.principal_id',true),'tenant',project_tenant,
        'transaction',pg_current_xact_id()::text,'backend',pg_backend_pid(),
        'manifest_sha256',encode(public.digest(convert_to(p_manifest,'UTF8'),'sha256'),'hex'),
        'ontology',ontology,'read_tuple',public.lodge_combine_access_tuples(p_project,reads),
        'export_tuple',public.lodge_combine_access_tuples(p_project,exports));
END
$fn$;

CREATE FUNCTION lodge_capture_pipeline_snapshot(p_payload text,p_signature text,p_manifest text)
RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE claim jsonb; manifest jsonb:=p_manifest::jsonb; receipt uuid; node public.managed_pipeline_run_nodes;
    target_kind text; target_id uuid; logical_id uuid; target record; target_table text;
BEGIN
    claim:=lodge_private.verify_auth_assertion(p_payload,p_signature,'lodge-db:pipeline-snapshot');
    SELECT * INTO node FROM public.managed_pipeline_run_nodes WHERE id=(claim->>'node')::uuid;
    IF claim->>'transaction' IS DISTINCT FROM pg_current_xact_id()::text
        OR claim->>'backend' IS DISTINCT FROM pg_backend_pid()::text
        OR claim->>'actor' IS DISTINCT FROM nullif(current_setting('lodge.principal_id',true),'')
        OR current_setting('lodge.principal_kind',true) IS DISTINCT FROM 'user'
        OR claim->>'tenant' IS DISTINCT FROM nullif(current_setting('lodge.tenant_id',true),'')
        OR claim->>'manifest_sha256' IS DISTINCT FROM encode(public.digest(convert_to(p_manifest,'UTF8'),'sha256'),'hex')
        OR node.id IS NULL OR node.run_id::text IS DISTINCT FROM claim->>'run'
        OR node.project_id::text IS DISTINCT FROM claim->>'project'
        OR node.tenant_id::text IS DISTINCT FROM claim->>'tenant'
        OR NOT lodge_private.transfer_principal_current(node.project_id) THEN
        RAISE EXCEPTION 'Exact signed pipeline snapshot required' USING ERRCODE='42501';
    END IF;
    INSERT INTO lodge_private.pipeline_snapshot_evidence(project_id,tenant_id,run_id,node_id,actor_id,
        purpose,digest,source_manifest,read_tuple,export_tuple)
    VALUES(node.project_id,node.tenant_id,node.run_id,node.id,(claim->>'actor')::uuid,
        manifest->>'purpose',manifest->>'digest',manifest||jsonb_build_object('ontology',claim->'ontology'),(claim->>'read_tuple')::uuid,(claim->>'export_tuple')::uuid)
    RETURNING id INTO receipt;
    IF manifest->'target' IS NOT NULL AND manifest->'target'<>'null'::jsonb THEN
        target_kind:=manifest->'target'->>'asset_kind'; target_id:=(manifest->'target'->>'asset_id')::uuid;
        IF target_kind NOT IN ('file','document','datatable','document_workspace') OR manifest->>'purpose'<>'output' THEN
            RAISE EXCEPTION 'Exact newly produced artifact required' USING ERRCODE='42501'; END IF;
        target_table:=lodge_private.access_asset_table(target_kind);
        EXECUTE format('SELECT r.project_id,r.tenant_id,r.created_at,r.updated_at,to_jsonb(r)->>''created_by'' AS creator '
            'FROM public.%I r WHERE r.id=$1 FOR UPDATE',target_table) INTO target USING target_id;
        IF target.project_id IS DISTINCT FROM node.project_id OR target.tenant_id IS DISTINCT FROM node.tenant_id
            OR node.started_at IS NULL
            OR manifest->'target'->>'mode' NOT IN ('create','write')
            OR (manifest->'target'->>'mode'='create' AND target.created_at<node.started_at)
            OR (manifest->'target'->>'mode'='write' AND target.updated_at<node.started_at)
            OR target.created_at>clock_timestamp()
            OR (manifest->'target'->>'mode'='create' AND target.creator IS NOT NULL AND target.creator IS DISTINCT FROM claim->>'actor'
                AND NOT EXISTS(SELECT 1 FROM public.functions f
                    WHERE f.id::text=node.counts->>'function_id'
                        AND f.created_by::text=target.creator))
            OR NOT EXISTS(SELECT 1 FROM public.asset_edges e
                WHERE e.upstream_kind='workflow_automation' AND e.upstream_id=node.definition_id
                    AND e.downstream_kind=target_kind AND e.downstream_id=target_id
                    AND e.edge_type='produces' AND e.tenant_id=node.tenant_id
                    AND e.locator->>'run_id'=node.run_id::text
                    AND e.locator->>'run_node_id'=node.id::text
                    AND e.created_by::text=claim->>'actor' AND e.created_at>=node.started_at) THEN
            RAISE EXCEPTION 'Unambiguous newly produced artifact required' USING ERRCODE='42501'; END IF;
        PERFORM public.lodge_admitted_tuple_evidence(node.project_id,target_kind,target_id,'write',NULL);
        logical_id:=lodge_private.logical_access_target(node.project_id,target_kind,target_id);
        IF claim->>'read_tuple' IS NOT NULL THEN
            INSERT INTO public.access_requirement_contributions(tenant_id,project_id,target_kind,target_id,
                source_kind,source_id,tuple_id) VALUES(node.tenant_id,node.project_id,target_kind,logical_id,
                'direct',receipt,(claim->>'read_tuple')::uuid) ON CONFLICT DO NOTHING;
            PERFORM public.lodge_recompute_access_requirement(node.project_id,target_kind,logical_id);
        END IF;
        IF claim->>'export_tuple' IS NOT NULL THEN
            INSERT INTO lodge_private.operation_rule_contributions(project_id,target_kind,target_id,
                operation,property_name,source_kind,source_id,tuple_id)
            VALUES(node.project_id,target_kind,logical_id,'export','','copy',receipt,(claim->>'export_tuple')::uuid)
                ON CONFLICT DO NOTHING;
        END IF;
    END IF;
    RETURN receipt;
END
$fn$;

CREATE FUNCTION lodge_require_pipeline_snapshot(p_project uuid,p_run uuid,p_node uuid,
    p_receipt uuid,p_digest text,p_operation text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE saved lodge_private.pipeline_snapshot_evidence; current_snapshot lodge_private.pipeline_snapshot_evidence;
    source jsonb; selected text[]; reference jsonb;
BEGIN
    saved:=lodge_private.pipeline_snapshot_admit(p_project,p_run,p_node,p_receipt,p_digest,p_operation);
    -- UNION deduplicates shared ancestors, so a diamond or a long pipeline
    -- checks each immutable receipt once instead of recursively doubling work.
    FOR reference IN
        WITH RECURSIVE wanted(reference) AS (
            SELECT jsonb_build_object('receipt_id',p_receipt,'run_id',p_run,'node_id',p_node,'digest',p_digest)
            UNION
            SELECT parent.value FROM wanted w
            JOIN lodge_private.pipeline_snapshot_evidence e ON e.id=(w.reference->>'receipt_id')::uuid
            CROSS JOIN LATERAL jsonb_array_elements(e.source_manifest->'parents') parent
        ) SELECT w.reference FROM wanted w
    LOOP
        current_snapshot:=lodge_private.pipeline_snapshot_admit(p_project,(reference->>'run_id')::uuid,(reference->>'node_id')::uuid,
            (reference->>'receipt_id')::uuid,reference->>'digest',p_operation);
        FOR source IN SELECT value FROM jsonb_array_elements(current_snapshot.source_manifest->'sources') LOOP
            selected:=CASE WHEN source->'properties'='null'::jsonb OR NOT source ? 'properties' THEN NULL
                ELSE ARRAY(SELECT jsonb_array_elements_text(source->'properties')) END;
            IF source->>'asset_kind'='document' THEN
                PERFORM public.lodge_admitted_document_payload_evidence(p_project,(source->>'asset_id')::uuid,p_operation);
            ELSE
                PERFORM public.lodge_admitted_tuple_evidence(p_project,source->>'asset_kind',
                    (source->>'asset_id')::uuid,p_operation,selected);
            END IF;
        END LOOP;
    END LOOP;
    RETURN saved.source_manifest;
END
$fn$;

CREATE FUNCTION lodge_pipeline_input_snapshot(p_project uuid,p_run uuid,p_node uuid)
RETURNS jsonb LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT jsonb_build_object('snapshot',jsonb_build_object('receipt_id',e.id,'run_id',e.run_id,'node_id',e.node_id,'digest',e.digest))
    FROM lodge_private.pipeline_snapshot_evidence e WHERE e.project_id=p_project AND e.run_id=p_run
        AND e.node_id=p_node AND e.purpose='input' AND e.tenant_id::text=current_setting('lodge.tenant_id',true)
        AND lodge_private.transfer_principal_current(p_project) ORDER BY e.created_at DESC,e.id DESC LIMIT 1
$fn$;
REVOKE ALL ON FUNCTION lodge_pipeline_input_snapshot(uuid,uuid,uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_pipeline_snapshot_context(uuid,uuid,uuid,text),
    lodge_capture_pipeline_snapshot(text,text,text),
    lodge_require_pipeline_snapshot(uuid,uuid,uuid,uuid,text,text) FROM PUBLIC;
DO $grant$ BEGIN IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='lodge_app') THEN
    GRANT EXECUTE ON FUNCTION lodge_pipeline_snapshot_source_evidence(uuid,jsonb),
        lodge_pipeline_input_snapshot(uuid,uuid,uuid),
        lodge_pipeline_snapshot_context(uuid,uuid,uuid,text),
        lodge_capture_pipeline_snapshot(text,text,text),
        lodge_require_pipeline_snapshot(uuid,uuid,uuid,uuid,text,text) TO lodge_app;
END IF; END $grant$;
