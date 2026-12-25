CREATE OR REPLACE FUNCTION lodge_private.model_source_evidence(
    p_project uuid,p_tenant uuid,p_actor uuid,p_sources jsonb
) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE previous_kind text:=current_setting('lodge.principal_kind',true);
    previous_actor text:=current_setting('lodge.principal_id',true);
    previous_tenant text:=current_setting('lodge.tenant_id',true); result jsonb;
BEGIN
    PERFORM set_config('lodge.principal_kind','user',true);
    PERFORM set_config('lodge.principal_id',p_actor::text,true);
    PERFORM set_config('lodge.tenant_id',coalesce(p_tenant::text,''),true);
    result:=public.lodge_pipeline_snapshot_source_evidence(p_project,p_sources);
    PERFORM set_config('lodge.principal_kind',coalesce(previous_kind,''),true);
    PERFORM set_config('lodge.principal_id',coalesce(previous_actor,''),true);
    PERFORM set_config('lodge.tenant_id',coalesce(previous_tenant,''),true);
    RETURN result;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.model_source_evidence(uuid,uuid,uuid,jsonb) FROM PUBLIC;

CREATE OR REPLACE FUNCTION lodge_model_snapshot_command(p_payload text,p_signature text,p_data text)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE proof jsonb; command text; kind text; identifier uuid; actor uuid; worker boolean;
    project uuid; tenant uuid; branch uuid; row_actor uuid; digest text; sources jsonb;
    captured lodge_private.model_snapshot_receipts%ROWTYPE;
    parent lodge_private.model_snapshot_receipts%ROWTYPE; parent_ref jsonb; data jsonb;
    input_runs uuid[]:='{}'; reads uuid[]:='{}'; exports uuid[]:='{}'; schema_keys uuid[]; schema_tuple uuid; evidence jsonb; required uuid[]; fresh boolean;
    target public.data_tables%ROWTYPE; logical_id uuid; read_floor uuid; export_floor uuid;
    previous_kind text; previous_actor text; previous_tenant text;
    run public.model_runs%ROWTYPE; version public.model_versions%ROWTYPE;
BEGIN
    proof:=lodge_private.verify_auth_assertion(p_payload,p_signature,'lodge-db:model-snapshot');
    IF proof-ARRAY['v','aud','iat','exp','nonce','command','kind','id','worker','actor','tenant',
        'branch','operation','transaction','backend','data_sha256']<>'{}'::jsonb
      OR proof->>'transaction' IS DISTINCT FROM pg_current_xact_id()::text
      OR (proof->>'backend')::integer IS DISTINCT FROM pg_backend_pid()
      OR (p_data IS NOT NULL AND encode(public.digest(convert_to(p_data,'UTF8'),'sha256'),'hex')
          IS DISTINCT FROM proof->>'data_sha256') THEN
        RAISE EXCEPTION 'Invalid model access command' USING ERRCODE='42501';
    END IF;
    command:=proof->>'command'; kind:=proof->>'kind'; identifier:=(proof->>'id')::uuid;
    actor:=(proof->>'actor')::uuid; worker:=coalesce((proof->>'worker')::boolean,false);
    IF kind='run' THEN
        SELECT * INTO STRICT run FROM public.model_runs WHERE id=identifier;
        project:=run.project_id; tenant:=run.tenant_id; branch:=run.project_branch_id;
        row_actor:=run.requested_by; digest:=lodge_private.model_run_digest(identifier);
        sources:=lodge_private.model_run_sources(identifier);
        SELECT lodge_private.model_current_row(xmin) INTO fresh
            FROM public.model_runs WHERE id=identifier;
    ELSIF kind='version' THEN
        SELECT * INTO STRICT version FROM public.model_versions WHERE id=identifier;
        project:=version.project_id; tenant:=version.tenant_id; branch:=version.project_branch_id;
        row_actor:=version.created_by; digest:=lodge_private.model_version_digest(identifier);
        SELECT lodge_private.model_current_row(xmin) INTO fresh
            FROM public.model_versions WHERE id=identifier;
    ELSE RAISE EXCEPTION 'Invalid model content kind' USING ERRCODE='42501'; END IF;
    IF tenant IS DISTINCT FROM (proof->>'tenant')::uuid OR branch IS DISTINCT FROM (proof->>'branch')::uuid
      OR NOT EXISTS(SELECT 1 FROM public.users u WHERE u.id=actor AND u.is_active
          AND (u.tenant_id IS NOT DISTINCT FROM tenant OR u.is_admin)) THEN
        RAISE EXCEPTION 'Model reader is unavailable' USING ERRCODE='42501';
    END IF;
    IF NOT worker AND (current_setting('lodge.principal_kind',true) IS DISTINCT FROM 'user'
        OR current_setting('lodge.principal_id',true) IS DISTINCT FROM actor::text
        OR nullif(current_setting('lodge.tenant_id',true),'')::uuid IS DISTINCT FROM tenant) THEN
        RAISE EXCEPTION 'Current model reader is required' USING ERRCODE='42501';
    END IF;
    SELECT * INTO captured FROM lodge_private.model_snapshot_receipts
        WHERE subject_kind=kind AND subject_id=identifier;
    IF captured.subject_id IS NOT NULL AND (captured.digest IS DISTINCT FROM digest
        OR captured.project_id<>project OR captured.tenant_id IS DISTINCT FROM tenant
        OR captured.branch_id IS DISTINCT FROM branch OR captured.actor_id IS DISTINCT FROM row_actor) THEN
        RAISE EXCEPTION 'Model content changed after its access capture' USING ERRCODE='42501';
    END IF;
    IF command='protect_output' AND kind='run' THEN
        IF NOT worker OR actor<>row_actor OR captured.captured_at IS NULL OR p_data IS NULL
            OR run.status NOT IN ('running','provisioning','succeeded') THEN
            RAISE EXCEPTION 'A captured model run output is required' USING ERRCODE='42501'; END IF;
        SELECT * INTO STRICT target FROM public.data_tables WHERE id=(p_data::jsonb->>'table_id')::uuid FOR UPDATE;
        IF target.project_id<>project OR target.tenant_id IS DISTINCT FROM tenant
            OR target.project_branch_id IS DISTINCT FROM branch
            OR target.updated_at<run.admitted_at
            OR NOT EXISTS(SELECT 1 FROM public.data_tables WHERE id=target.id
                AND lodge_private.model_current_row(xmin))
            OR NOT EXISTS(SELECT 1 FROM public.data_table_transactions tx
                WHERE tx.id=(p_data::jsonb->>'transaction_id')::uuid AND tx.datatable_id=target.id
                  AND tx.tenant_id IS NOT DISTINCT FROM tenant
                  AND tx.project_branch_id IS NOT DISTINCT FROM branch AND lodge_private.model_current_row(tx.xmin))
            OR NOT EXISTS(SELECT 1 FROM public.asset_edges e WHERE e.upstream_kind='model'
                AND e.upstream_id=run.model_id AND e.downstream_kind='datatable' AND e.downstream_id=target.id
                AND e.tenant_id IS NOT DISTINCT FROM tenant AND e.edge_type='produces'
                AND e.edge_metadata->>'model_run_id'=run.id::text
                AND e.edge_metadata->>'input_manifest_sha256'=run.input_manifest_sha256
                AND e.downstream_locator->>'transaction_id'=p_data::jsonb->>'transaction_id'
                AND lodge_private.model_current_row(e.xmin)) THEN
            RAISE EXCEPTION 'Exact newly produced model table required' USING ERRCODE='42501'; END IF;
        previous_kind:=current_setting('lodge.principal_kind',true);
        previous_actor:=current_setting('lodge.principal_id',true);
        previous_tenant:=current_setting('lodge.tenant_id',true);
        PERFORM set_config('lodge.principal_kind','user',true);
        PERFORM set_config('lodge.principal_id',actor::text,true);
        PERFORM set_config('lodge.tenant_id',coalesce(tenant::text,''),true);
        PERFORM public.lodge_admitted_tuple_evidence(project,'datatable',target.id,'write',NULL);
        evidence:=lodge_private.model_source_evidence(project,tenant,actor,captured.sources);
        reads:=captured.read_tuples||ARRAY(SELECT value::uuid FROM jsonb_array_elements_text(evidence->'read_tuples'))
            ||ARRAY(SELECT value::uuid FROM jsonb_array_elements_text(p_data::jsonb->'read_tuples'));
        exports:=captured.export_tuples||ARRAY(SELECT value::uuid FROM jsonb_array_elements_text(evidence->'export_tuples'))
            ||ARRAY(SELECT value::uuid FROM jsonb_array_elements_text(p_data::jsonb->'export_tuples'));
        IF EXISTS(SELECT 1 FROM unnest(reads||exports) needed(id) WHERE NOT EXISTS(SELECT 1
            FROM public.access_tuples t WHERE t.id=needed.id AND t.project_id=project)) THEN
            RAISE EXCEPTION 'Model output floor belongs to another project' USING ERRCODE='42501'; END IF;
        IF EXISTS(SELECT 1 FROM unnest(reads) needed(id) WHERE NOT EXISTS(
            SELECT 1 FROM public.principal_visible_tuples v WHERE v.project_id=project
              AND v.principal_kind='user' AND v.principal_id=actor::text AND v.tuple_id=needed.id)) THEN
            RAISE EXCEPTION 'The original model input is no longer readable' USING ERRCODE='42501'; END IF;
        read_floor:=public.lodge_combine_access_tuples(project,reads);
        export_floor:=public.lodge_combine_access_tuples(project,exports);
        logical_id:=lodge_private.logical_access_target(project,'datatable',target.id);
        IF read_floor IS NOT NULL THEN
            INSERT INTO public.access_requirement_contributions(tenant_id,project_id,target_kind,target_id,
                source_kind,source_id,tuple_id) VALUES(tenant,project,'datatable',logical_id,'direct',run.id,read_floor)
                ON CONFLICT DO NOTHING;
            PERFORM public.lodge_recompute_access_requirement(project,'datatable',logical_id);
        END IF;
        IF export_floor IS NOT NULL THEN
            INSERT INTO lodge_private.operation_rule_contributions(project_id,target_kind,target_id,operation,
                property_name,source_kind,source_id,tuple_id)
                VALUES(project,'datatable',logical_id,'export','','copy',run.id,export_floor) ON CONFLICT DO NOTHING;
        END IF;
        PERFORM set_config('lodge.principal_kind',coalesce(previous_kind,''),true);
        PERFORM set_config('lodge.principal_id',coalesce(previous_actor,''),true);
        PERFORM set_config('lodge.tenant_id',coalesce(previous_tenant,''),true);
        RETURN '{}'::jsonb;
    END IF;
    IF command='register' AND kind='run' THEN
        IF actor<>row_actor OR run.status<>'queued' OR run.phase<>'admitted' THEN
            RAISE EXCEPTION 'Only a new admitted run can register input evidence' USING ERRCODE='42501';
        END IF;
        IF captured.subject_id IS NOT NULL THEN RETURN '{}'::jsonb; END IF;
        IF NOT fresh THEN RAISE EXCEPTION 'Original model access evidence is missing' USING ERRCODE='55000'; END IF;
        INSERT INTO lodge_private.model_snapshot_receipts(subject_kind,subject_id,project_id,tenant_id,
            branch_id,actor_id,digest,sources) VALUES(kind,identifier,project,tenant,branch,actor,digest,sources);
        RETURN '{}'::jsonb;
    END IF;
    IF command='capture' THEN
        IF actor<>row_actor OR p_data IS NULL THEN
            RAISE EXCEPTION 'Exact model source publication is required' USING ERRCODE='42501'; END IF;
        data:=p_data::jsonb;
        IF captured.captured_at IS NOT NULL THEN RETURN '{}'::jsonb; END IF;
        IF kind='run' THEN
            IF NOT worker OR captured.subject_id IS NULL OR run.status<>'provisioning'
              OR run.phase<>'staging_inputs' OR run.cancel_requested_at IS NOT NULL
              OR run.provider_job_id IS NOT NULL OR run.started_at IS NOT NULL THEN
                RAISE EXCEPTION 'Original model input evidence is unavailable' USING ERRCODE='55000';
            END IF;
            input_runs:=ARRAY[identifier];
            SELECT coalesce(array_agg(value::uuid),'{}') INTO reads
                FROM jsonb_array_elements_text(data->'read_tuples');
            SELECT coalesce(array_agg(value::uuid),'{}') INTO exports
                FROM jsonb_array_elements_text(data->'export_tuples');
            SELECT array_agg(value::uuid) INTO schema_keys
                FROM jsonb_array_elements_text(coalesce(data->'schema_markings','[]'));
            IF cardinality(schema_keys)>0 THEN
                IF EXISTS(SELECT 1 FROM unnest(schema_keys) k(id) WHERE NOT EXISTS(
                    SELECT 1 FROM public.access_keys key JOIN public.access_dimensions d ON d.id=key.dimension_id
                    WHERE key.id=k.id AND key.project_id=project AND d.kind='marking')) THEN
                    RAISE EXCEPTION 'Historical schema marking is unavailable' USING ERRCODE='42501'; END IF;
                schema_tuple:=public.lodge_intern_access_tuple(project,'[]',schema_keys);
                reads:=array_append(reads,schema_tuple); exports:=array_append(exports,schema_tuple);
            END IF;
            IF run.source_model_version_id IS NOT NULL THEN
                parent_ref:=jsonb_build_object('kind','version','id',run.source_model_version_id);
            END IF;
        ELSE
            IF NOT fresh THEN RAISE EXCEPTION 'Original model version evidence is missing' USING ERRCODE='55000'; END IF;
            sources:=jsonb_build_array(jsonb_build_object('asset_kind','model','asset_id',version.model_id));
            IF version.training_summary->'bundle'->>'source_file_id' IS NOT NULL THEN
                sources:=sources||jsonb_build_array(jsonb_build_object('asset_kind','file',
                    'asset_id',version.training_summary->'bundle'->>'source_file_id'));
            END IF;
            reads:=ARRAY(SELECT value::uuid FROM jsonb_array_elements_text(coalesce(data->'read_tuples','[]')));
            exports:=ARRAY(SELECT value::uuid FROM jsonb_array_elements_text(coalesce(data->'export_tuples','[]')));
            IF version.training_run_id IS NOT NULL THEN
                parent_ref:=jsonb_build_object('kind','run','id',version.training_run_id);
            ELSIF coalesce(version.training_summary->'bundle'->>'base_version_id',
                version.training_summary->'bundle'->>'source_version_id') IS NOT NULL THEN
                parent_ref:=jsonb_build_object('kind','version','id',coalesce(
                    version.training_summary->'bundle'->>'base_version_id',
                    version.training_summary->'bundle'->>'source_version_id'));
            END IF;
            IF version.source_kind='uploaded_artifact' AND parent_ref IS NULL AND NOT EXISTS(
                SELECT 1 FROM jsonb_array_elements(sources) source
                WHERE source->>'asset_kind'='file' AND source->>'asset_id'=
                    version.training_summary->'bundle'->>'source_file_id')
              AND NOT EXISTS(SELECT 1 FROM public.model_assets m WHERE m.id=version.model_id
                AND version.training_summary->'bundle'->>'source'='editor'
                AND version.training_summary->'bundle'->>'source_revision'=m.source_revision::text
                AND version.training_summary->'bundle'->>'source_sha256'=m.source_sha256) THEN
                RAISE EXCEPTION 'The bundle source has no original evidence' USING ERRCODE='55000';
            END IF;
        END IF;
        IF parent_ref IS NOT NULL THEN
            SELECT * INTO parent FROM lodge_private.model_snapshot_receipts
                WHERE subject_kind=parent_ref->>'kind' AND subject_id=(parent_ref->>'id')::uuid;
            IF parent.captured_at IS NULL OR parent.project_id<>project OR parent.tenant_id IS DISTINCT FROM tenant
              OR parent.digest IS DISTINCT FROM (CASE parent.subject_kind WHEN 'run'
                THEN lodge_private.model_run_digest(parent.subject_id)
                ELSE lodge_private.model_version_digest(parent.subject_id) END) THEN
                RAISE EXCEPTION 'The original model source evidence is missing' USING ERRCODE='55000';
            END IF;
            input_runs:=input_runs||parent.input_runs;
            IF kind='version' AND parent.subject_kind='run' AND NOT EXISTS(
                SELECT 1 FROM public.model_runs WHERE id=parent.subject_id AND model_id=version.model_id AND run_kind='train'
                  AND project_branch_id IS NOT DISTINCT FROM branch) THEN
                RAISE EXCEPTION 'Training source belongs to another model' USING ERRCODE='42501'; END IF;
            IF kind='version' AND parent.subject_kind='version' AND NOT EXISTS(
                SELECT 1 FROM public.model_versions WHERE id=parent.subject_id AND model_id=coalesce(
                    (version.training_summary->'bundle'->>'source_model_id')::uuid,version.model_id)) THEN
                RAISE EXCEPTION 'The original bundle belongs to another model' USING ERRCODE='42501'; END IF;
            sources:=sources||parent.sources; reads:=reads||parent.read_tuples; exports:=exports||parent.export_tuples;
        END IF;
        SELECT coalesce(jsonb_agg(DISTINCT value),'[]') INTO sources FROM jsonb_array_elements(sources);
        evidence:=lodge_private.model_source_evidence(project,tenant,actor,sources);
        reads:=reads||ARRAY(SELECT value::uuid FROM jsonb_array_elements_text(evidence->'read_tuples'));
        exports:=exports||ARRAY(SELECT value::uuid FROM jsonb_array_elements_text(evidence->'export_tuples'));
        IF EXISTS(SELECT 1 FROM unnest(reads||exports) required(id) WHERE NOT EXISTS(
            SELECT 1 FROM public.access_tuples t WHERE t.project_id=project AND t.id=required.id)) THEN
            RAISE EXCEPTION 'Model evidence belongs to another project' USING ERRCODE='42501'; END IF;
        IF EXISTS(SELECT 1 FROM unnest(reads) needed(id) WHERE NOT EXISTS(
            SELECT 1 FROM public.principal_visible_tuples v WHERE v.project_id=project
              AND v.principal_kind='user' AND v.principal_id=actor::text AND v.tuple_id=needed.id)) THEN
            RAISE EXCEPTION 'The model actor cannot read an original input' USING ERRCODE='42501'; END IF;
        INSERT INTO lodge_private.model_snapshot_receipts(subject_kind,subject_id,project_id,tenant_id,branch_id,
            actor_id,digest,sources,input_runs,read_tuples,export_tuples,captured_at)
        VALUES(kind,identifier,project,tenant,branch,actor,digest,sources,input_runs,reads,exports,clock_timestamp())
        ON CONFLICT(subject_kind,subject_id) DO UPDATE SET sources=EXCLUDED.sources,
            input_runs=EXCLUDED.input_runs,read_tuples=EXCLUDED.read_tuples,export_tuples=EXCLUDED.export_tuples,captured_at=EXCLUDED.captured_at WHERE model_snapshot_receipts.captured_at IS NULL;
        RETURN '{}'::jsonb;
    END IF;
    IF command<>'require' OR proof->>'operation' NOT IN ('read','export') THEN
        RAISE EXCEPTION 'Invalid model disclosure' USING ERRCODE='42501'; END IF;
    IF captured.subject_id IS NULL OR (captured.captured_at IS NULL
        AND (kind<>'run' OR run.started_at IS NOT NULL OR run.provider_job_id IS NOT NULL
            OR run.result_manifest_key IS NOT NULL OR coalesce(run.result_summary,'null') NOT IN ('{}'::jsonb,'null'::jsonb))) THEN
        RAISE EXCEPTION 'Original model access evidence is missing' USING ERRCODE='55000'; END IF;
    IF EXISTS(SELECT 1 FROM unnest(captured.input_runs) r(id)
        LEFT JOIN lodge_private.model_snapshot_receipts saved ON saved.subject_kind='run' AND saved.subject_id=r.id
        WHERE saved.captured_at IS NULL OR saved.digest IS DISTINCT FROM lodge_private.model_run_digest(r.id)) THEN
        RAISE EXCEPTION 'Original model input evidence changed' USING ERRCODE='42501'; END IF;
    evidence:=lodge_private.model_source_evidence(project,tenant,actor,captured.sources);
    reads:=coalesce(captured.read_tuples,'{}')||ARRAY(
        SELECT value::uuid FROM jsonb_array_elements_text(evidence->'read_tuples'));
    exports:=coalesce(captured.export_tuples,'{}')||ARRAY(
        SELECT value::uuid FROM jsonb_array_elements_text(evidence->'export_tuples'));
    required:=reads;
    IF proof->>'operation'='export' THEN
        required:=required||exports;
    END IF;
    IF EXISTS(SELECT 1 FROM unnest(required) needed(id) WHERE NOT EXISTS(
        SELECT 1 FROM public.principal_visible_tuples v WHERE v.project_id=project
          AND v.principal_kind='user' AND v.principal_id=actor::text AND v.tuple_id=needed.id)) THEN
        RAISE EXCEPTION 'Model source access was withdrawn' USING ERRCODE='42501'; END IF;
    RETURN jsonb_build_object('read_tuples',reads,
        'export_tuples',exports,'sources',captured.sources,
        'input_runs',captured.input_runs,'captured',captured.captured_at IS NOT NULL);
END
$fn$;
REVOKE ALL ON FUNCTION lodge_model_snapshot_command(text,text,text) FROM PUBLIC;
