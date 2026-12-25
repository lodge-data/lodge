-- Admit many assets of one kind in one pass. The per-asset
-- lodge_admitted_tuple_evidence delegates here with a one-element array, so a
-- single asset and a set apply exactly the same predicates from one body.
CREATE FUNCTION lodge_private.admitted_tuple_evidence_set(p_project uuid,p_kind text,p_assets uuid[],
    p_operation text,p_properties text[] DEFAULT NULL)
RETURNS SETOF uuid LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE source_table text:=lodge_private.access_asset_table(p_kind);
    unavailable boolean; records uuid[]; requirements uuid[];
BEGIN
    IF source_table IS NULL THEN RAISE EXCEPTION 'Unsupported asset kind' USING ERRCODE='23514'; END IF;
    IF coalesce(cardinality(p_assets),0)=0 THEN RETURN; END IF;
    -- A missing row, a row from another project, or a row from another tenant
    -- refuses the whole set, as it refuses that one asset.
    EXECUTE format('SELECT coalesce(bool_or(r.project_id IS DISTINCT FROM $2 OR '
        '(coalesce(r.tenant_id,p.tenant_id) IS NOT NULL AND coalesce(r.tenant_id,p.tenant_id) IS DISTINCT FROM '
        'nullif(current_setting(''lodge.tenant_id'',true),'''')::uuid)),false),'
        'coalesce(array_agg(DISTINCT r.access_tuple_id) FILTER (WHERE r.access_tuple_id IS NOT NULL),''{}'') '
        'FROM unnest($1) wanted(id) LEFT JOIN (public.%I r JOIN public.projects p ON p.id=r.project_id) '
        'ON r.id=wanted.id',source_table) INTO unavailable,records USING p_assets,p_project;
    IF unavailable OR NOT public.lodge_has_access_principal()
       OR NOT lodge_private.transfer_principal_current(p_project)
       OR EXISTS(SELECT 1 FROM public.lodge_denied_access_operations(p_project,p_kind,p_assets,'read'))
       OR EXISTS(SELECT 1 FROM public.lodge_denied_access_operations(p_project,p_kind,p_assets,p_operation)
            WHERE property_name='' OR p_properties IS NULL OR property_name=ANY(p_properties)) THEN
        RAISE EXCEPTION 'The selected content is not available for this operation' USING ERRCODE='42501';
    END IF;
    requirements:=ARRAY(
        WITH targets AS MATERIALIZED (
            SELECT DISTINCT coalesce(i.logical_asset_id,wanted.id) AS logical_id
            FROM unnest(p_assets) wanted(id) LEFT JOIN lodge_private.asset_access_instances i
                ON i.project_id=p_project AND i.asset_kind=p_kind AND i.asset_id=wanted.id
        )
        SELECT unnest(records)
        UNION SELECT c.tuple_id FROM targets t JOIN lodge_private.access_field_sources c
            ON c.project_id=p_project AND c.target_kind=p_kind AND c.target_id=t.logical_id
            WHERE p_properties IS NULL OR c.property_name=ANY(p_properties)
        UNION SELECT c.tuple_id FROM targets t JOIN lodge_private.operation_rule_contributions c
            ON c.project_id=p_project AND c.target_kind=p_kind AND c.target_id=t.logical_id
            WHERE c.operation=p_operation
              AND (c.property_name='' OR p_properties IS NULL OR c.property_name=ANY(p_properties)));
    IF EXISTS(SELECT 1 FROM unnest(requirements) requirement WHERE NOT EXISTS(
        SELECT 1 FROM public.principal_visible_tuples v WHERE v.project_id=p_project
            AND v.tuple_id=requirement AND v.principal_kind=current_setting('lodge.principal_kind',true)
            AND v.principal_id=current_setting('lodge.principal_id',true))) THEN
        RAISE EXCEPTION 'The selected content is not available for this operation' USING ERRCODE='42501';
    END IF;
    RETURN QUERY SELECT unnest(requirements);
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.admitted_tuple_evidence_set(uuid,text,uuid[],text,text[]) FROM PUBLIC;

CREATE OR REPLACE FUNCTION lodge_admitted_tuple_evidence(p_project uuid,p_kind text,p_asset uuid,
    p_operation text,p_properties text[] DEFAULT NULL)
RETURNS SETOF uuid LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path=pg_catalog,public,pg_temp AS $fn$
BEGIN
    RETURN QUERY SELECT lodge_private.admitted_tuple_evidence_set(p_project,p_kind,ARRAY[p_asset],
        p_operation,p_properties);
END
$fn$;

-- Verify many immutable receipts and all their ancestors at once. Each
-- distinct receipt is admitted once and each distinct expanded source is
-- checked once, so the steps of one run that share ancestors and sources do
-- not repeat the work. Any refusal refuses the whole set.
CREATE FUNCTION lodge_require_pipeline_snapshots(p_project uuid,p_references jsonb,p_operation text)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE reference jsonb; receipts uuid[]:='{}'; verified jsonb; expanded jsonb; ontology boolean; manifests jsonb;
    selected text[]; batch record; source jsonb; asset uuid;
BEGIN
    IF jsonb_typeof(p_references) IS DISTINCT FROM 'array' OR jsonb_array_length(p_references)=0 THEN
        RAISE EXCEPTION 'Selected pipeline snapshots are unavailable' USING ERRCODE='42501';
    END IF;
    FOR reference IN
        WITH RECURSIVE wanted(reference) AS (
            SELECT jsonb_build_object('receipt_id',r.value->>'receipt_id','run_id',r.value->>'run_id',
                'node_id',r.value->>'node_id','digest',r.value->>'digest')
            FROM jsonb_array_elements(p_references) r
            UNION
            SELECT jsonb_build_object('receipt_id',parent.value->>'receipt_id','run_id',parent.value->>'run_id',
                'node_id',parent.value->>'node_id','digest',parent.value->>'digest')
            FROM wanted w
            JOIN lodge_private.pipeline_snapshot_evidence e ON e.id=(w.reference->>'receipt_id')::uuid
            CROSS JOIN LATERAL jsonb_array_elements(e.source_manifest->'parents') parent
        ) SELECT w.reference FROM wanted w
    LOOP
        receipts:=receipts||(lodge_private.pipeline_snapshot_admit(p_project,(reference->>'run_id')::uuid,
            (reference->>'node_id')::uuid,(reference->>'receipt_id')::uuid,reference->>'digest',p_operation)).id;
    END LOOP;
    -- Expansion is per source, so expanding the distinct union once equals
    -- expanding each receipt's sources separately.
    SELECT coalesce(jsonb_agg(DISTINCT s.value),'[]'::jsonb) INTO verified
        FROM lodge_private.pipeline_snapshot_evidence e
        CROSS JOIN LATERAL jsonb_array_elements(e.source_manifest->'sources') s
        WHERE e.id=ANY(receipts);
    SELECT coalesce(jsonb_agg(DISTINCT value),'[]'::jsonb) INTO expanded
        FROM jsonb_array_elements(lodge_private.pipeline_expand_sources(p_project,verified));
    FOR batch IN
        SELECT s.value->>'asset_kind' AS kind,
            CASE WHEN s.value->'properties'='null'::jsonb OR NOT s.value ? 'properties' THEN NULL
                ELSE s.value->'properties' END AS properties,
            array_agg((s.value->>'asset_id')::uuid) AS assets
        FROM jsonb_array_elements(expanded) s
        GROUP BY 1,2
    LOOP
        selected:=CASE WHEN batch.properties IS NULL THEN NULL
            ELSE ARRAY(SELECT jsonb_array_elements_text(batch.properties)) END;
        IF batch.kind='document' AND selected IS NULL THEN
            FOREACH asset IN ARRAY batch.assets LOOP
                PERFORM public.lodge_admitted_document_payload_evidence(p_project,asset,p_operation);
            END LOOP;
        ELSE
            PERFORM lodge_private.admitted_tuple_evidence_set(p_project,batch.kind,batch.assets,
                p_operation,selected);
        END IF;
    END LOOP;
    FOR source IN SELECT value FROM jsonb_array_elements(expanded) WHERE value ? 'document_units' LOOP
        PERFORM lodge_private.pipeline_document_units(p_project,(source->>'asset_id')::uuid,source->'document_units');
    END LOOP;
    -- Each receipt's own flag already includes its ancestors' at capture.
    SELECT coalesce(bool_or(coalesce((e.source_manifest->>'ontology')::boolean,false)),false),
            coalesce(jsonb_object_agg(e.id::text,e.source_manifest),'{}'::jsonb)
        INTO ontology,manifests
        FROM lodge_private.pipeline_snapshot_evidence e
        WHERE e.id IN (SELECT (r.value->>'receipt_id')::uuid FROM jsonb_array_elements(p_references) r);
    RETURN jsonb_build_object('ontology',ontology,'verified_sources',verified,'manifests',manifests);
END
$fn$;
REVOKE ALL ON FUNCTION lodge_require_pipeline_snapshots(uuid,jsonb,text) FROM PUBLIC;

-- Kept for API replicas still serving during the rolling deploy; the current
-- runtime calls lodge_require_pipeline_snapshots directly.
CREATE OR REPLACE FUNCTION lodge_require_pipeline_snapshot(p_project uuid,p_run uuid,p_node uuid,
    p_receipt uuid,p_digest text,p_operation text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE verified jsonb;
BEGIN
    verified:=public.lodge_require_pipeline_snapshots(p_project,jsonb_build_array(jsonb_build_object(
        'receipt_id',p_receipt,'run_id',p_run,'node_id',p_node,'digest',p_digest)),p_operation);
    RETURN (verified->'manifests'->(p_receipt::text))
        ||jsonb_build_object('verified_sources',verified->'verified_sources');
END
$fn$;
