CREATE OR REPLACE FUNCTION lodge_pipeline_snapshot_context(p_project uuid,p_run uuid,p_node uuid,p_manifest text)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE manifest jsonb:=p_manifest::jsonb; evidence jsonb; parent jsonb; saved lodge_private.pipeline_snapshot_evidence;
    reads uuid[]:='{}'; exports uuid[]:='{}'; project_tenant uuid; ontology boolean:=false; markings uuid[];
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
    markings:=lodge_private.canonical_marking_ids(p_project,ARRAY(SELECT value::uuid
        FROM jsonb_array_elements_text(coalesce(manifest->'table_read_markings','[]'))));
    IF EXISTS(SELECT 1 FROM unnest(markings) key WHERE NOT EXISTS(
        SELECT 1 FROM public.lodge_principal_cleared_markings(p_project) cleared WHERE cleared=key)) THEN
        RAISE EXCEPTION 'Selected historical columns are unavailable' USING ERRCODE='42501';
    END IF;
    IF cardinality(markings)>0 THEN
        reads:=array_append(reads,public.lodge_intern_access_tuple(p_project,'[]'::jsonb,markings));
    END IF;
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


CREATE OR REPLACE FUNCTION lodge_require_pipeline_snapshot(p_project uuid,p_run uuid,p_node uuid,
    p_receipt uuid,p_digest text,p_operation text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE saved lodge_private.pipeline_snapshot_evidence; current_snapshot lodge_private.pipeline_snapshot_evidence;
    source jsonb; selected text[]; reference jsonb; verified_sources jsonb:='[]'; expanded jsonb;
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
        verified_sources:=verified_sources||(current_snapshot.source_manifest->'sources');
        expanded:=lodge_private.pipeline_expand_sources(p_project,current_snapshot.source_manifest->'sources');
        FOR source IN SELECT value FROM jsonb_array_elements(expanded) LOOP
            selected:=CASE WHEN source->'properties'='null'::jsonb OR NOT source ? 'properties' THEN NULL
                ELSE ARRAY(SELECT jsonb_array_elements_text(source->'properties')) END;
            IF source->>'asset_kind'='document' AND selected IS NULL THEN
                PERFORM public.lodge_admitted_document_payload_evidence(p_project,(source->>'asset_id')::uuid,p_operation);
            ELSE
                PERFORM public.lodge_admitted_tuple_evidence(p_project,source->>'asset_kind',
                    (source->>'asset_id')::uuid,p_operation,selected);
            END IF;
            IF source ? 'document_units' THEN
                PERFORM lodge_private.pipeline_document_units(p_project,(source->>'asset_id')::uuid,source->'document_units');
            END IF;
        END LOOP;
    END LOOP;
    RETURN saved.source_manifest||jsonb_build_object('verified_sources',verified_sources);
END
$fn$;


-- An exact initial workbench checkpoint distinguishes a current invocation's
-- computed files from unproved pre-existing sandbox bytes. It stores no path
-- content and grants no access beyond the immutable receipt's current reader.
CREATE FUNCTION lodge_pipeline_staging_snapshot(p_project uuid,p_run uuid,p_node uuid,p_digest text)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE saved lodge_private.pipeline_snapshot_evidence;
BEGIN
    PERFORM lodge_private.pipeline_snapshot_asset_evidence(p_project,'[]');
    SELECT * INTO saved FROM lodge_private.pipeline_snapshot_evidence
        WHERE project_id=p_project AND run_id=p_run AND node_id=p_node
            AND purpose='input' AND digest=p_digest ORDER BY created_at DESC,id DESC LIMIT 1;
    IF saved.id IS NULL THEN RETURN NULL; END IF;
    PERFORM lodge_private.pipeline_snapshot_admit(p_project,p_run,p_node,saved.id,p_digest,'read');
    RETURN jsonb_build_object('snapshot',jsonb_build_object('receipt_id',saved.id,'run_id',p_run,
        'node_id',p_node,'digest',p_digest));
END
$fn$;
REVOKE ALL ON FUNCTION lodge_pipeline_staging_snapshot(uuid,uuid,uuid,text) FROM PUBLIC;
