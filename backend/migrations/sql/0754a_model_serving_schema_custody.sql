-- Complete captured/current schema floors in the existing signed serving intent.
CREATE OR REPLACE FUNCTION lodge_model_serving_intent(p_proof text,p_signature text,p_data text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE proof jsonb; subject jsonb; body jsonb; data jsonb;
    saved lodge_private.model_serving_intents%ROWTYPE;
    version_saved lodge_private.model_snapshot_receipts%ROWTYPE;
    kind text; command text; identity uuid; project uuid; tenant uuid; branch uuid; actor uuid;
    sources jsonb; targets jsonb; evidence jsonb; reads uuid[]; exports uuid[]; target jsonb;
    properties text[]; property text; read_floor uuid; export_floor uuid; logical_id uuid;
    operation_id uuid; operation_ids uuid[]; schema_keys uuid[]; schema_tuple uuid;
    inference public.model_inference_requests%ROWTYPE; use_state jsonb;
BEGIN
    proof:=lodge_private.verify_auth_assertion(p_proof,p_signature,'lodge-db:model-serving-intent');
    IF proof-ARRAY['v','aud','iat','exp','nonce','kind','id','command','actor','worker',
        'tenant','branch','transaction','backend','data_sha256','reader_kind']<>'{}'::jsonb
      OR proof->>'transaction' IS DISTINCT FROM pg_current_xact_id()::text
      OR (proof->>'backend')::integer IS DISTINCT FROM pg_backend_pid()
      OR proof->>'data_sha256' IS DISTINCT FROM (CASE WHEN p_data IS NULL THEN NULL
          ELSE encode(public.digest(convert_to(p_data,'UTF8'),'sha256'),'hex') END) THEN
        RAISE EXCEPTION 'Exact authenticated serving intent required' USING ERRCODE='42501'; END IF;
    kind:=proof->>'kind'; identity:=(proof->>'id')::uuid; command:=proof->>'command';
    IF kind='operation' AND command='requests' THEN
        SELECT r.project_id,r.tenant_id,r.project_branch_id INTO project,tenant,branch
            FROM public.ontology_operation_runs r WHERE r.id=identity;
        IF project IS NULL OR p_data IS NULL
          OR proof->>'worker' IS DISTINCT FROM 'false'
          OR current_setting('lodge.principal_kind',true) IS DISTINCT FROM proof->>'reader_kind'
          OR nullif(proof->>'reader_kind','') IS NULL
          OR current_setting('lodge.principal_id',true) IS DISTINCT FROM proof->>'actor'
          OR tenant IS DISTINCT FROM (proof->>'tenant')::uuid
          OR branch IS DISTINCT FROM (proof->>'branch')::uuid
          OR nullif(current_setting('lodge.tenant_id',true),'')::uuid IS DISTINCT FROM tenant THEN
            RAISE EXCEPTION 'Current operation reader required' USING ERRCODE='42501'; END IF;
        data:=p_data::jsonb;
        IF jsonb_typeof(data->'operation_ids')<>'array'
          OR jsonb_array_length(data->'operation_ids')>500 THEN
            RAISE EXCEPTION 'Bounded operation request lookup required' USING ERRCODE='42501'; END IF;
        operation_ids:=ARRAY(SELECT value::uuid FROM jsonb_array_elements_text(data->'operation_ids'));
        IF EXISTS(SELECT 1 FROM unnest(operation_ids) requested(id) WHERE NOT EXISTS(
            SELECT 1 FROM public.ontology_operation_runs r WHERE r.id=requested.id
              AND r.project_id=project AND r.tenant_id IS NOT DISTINCT FROM tenant
              AND r.project_branch_id IS NOT DISTINCT FROM branch)) THEN
            RAISE EXCEPTION 'Operation request scope mismatch' USING ERRCODE='42501'; END IF;
        RETURN coalesce((SELECT jsonb_object_agg(i.operation_run_id::text,i.subject_id)
            FROM lodge_private.model_serving_intents i WHERE i.operation_run_id=ANY(operation_ids)
              AND i.project_id=project AND i.tenant_id IS NOT DISTINCT FROM tenant
              AND i.branch_id IS NOT DISTINCT FROM branch),'{}'::jsonb);
    END IF;
    IF command='capture_use' THEN
        IF kind<>'inference' THEN
            RAISE EXCEPTION 'Exact inference handoff required' USING ERRCODE='42501'; END IF;
        SELECT * INTO inference FROM public.model_inference_requests WHERE id=identity
            AND tenant_id IS NOT DISTINCT FROM (proof->>'tenant')::uuid
            AND project_branch_id IS NOT DISTINCT FROM (proof->>'branch')::uuid FOR UPDATE;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'Exact inference handoff scope required' USING ERRCODE='42501'; END IF;
    END IF;
    subject:=lodge_private.model_serving_subject(kind,identity); body:=subject->'body';
    project:=(body->>'project')::uuid; tenant:=(body->>'tenant')::uuid;
    branch:=(body->>'branch')::uuid;
    IF tenant IS DISTINCT FROM (proof->>'tenant')::uuid
      OR branch IS DISTINCT FROM (proof->>'branch')::uuid THEN
        RAISE EXCEPTION 'Serving intent scope changed' USING ERRCODE='42501'; END IF;
    SELECT * INTO saved FROM lodge_private.model_serving_intents
        WHERE subject_kind=kind AND subject_id=identity;
    IF saved.subject_id IS NOT NULL AND (saved.digest IS DISTINCT FROM subject->>'digest'
      OR saved.project_id<>project OR saved.tenant_id IS DISTINCT FROM tenant
      OR saved.branch_id IS DISTINCT FROM branch) THEN
        RAISE EXCEPTION 'Serving intent changed after admission' USING ERRCODE='42501'; END IF;
    IF command='actor' THEN
        IF proof->>'worker' IS DISTINCT FROM 'true' OR saved.subject_id IS NULL THEN
            RAISE EXCEPTION 'Original serving intent missing' USING ERRCODE='55000'; END IF;
        RETURN jsonb_build_object('actor_id',saved.actor_id);
    END IF;
    IF command='complete' THEN
        IF kind<>'inference' OR saved.subject_id IS NULL
          OR NOT coalesce((subject->>'fresh')::boolean,false)
          OR NOT EXISTS(SELECT 1 FROM public.model_inference_requests r WHERE r.id=identity
            AND r.status='succeeded' AND r.output_object_key IS NOT NULL
            AND r.output_sha256 ~ '^[0-9a-f]{64}$' AND r.output_size_bytes>0)
          OR (proof->>'worker' IS DISTINCT FROM 'true' AND (
            proof->>'actor' IS DISTINCT FROM saved.actor_id::text
            OR current_setting('lodge.principal_kind',true) IS DISTINCT FROM 'user'
            OR current_setting('lodge.principal_id',true) IS DISTINCT FROM saved.actor_id::text
            OR nullif(current_setting('lodge.tenant_id',true),'')::uuid IS DISTINCT FROM tenant))
          OR (saved.output_digest IS NOT NULL
            AND saved.output_digest IS DISTINCT FROM subject->>'output_digest') THEN
            RAISE EXCEPTION 'Exact original inference completion required' USING ERRCODE='42501'; END IF;
        UPDATE lodge_private.model_serving_intents SET output_digest=subject->>'output_digest'
            WHERE subject_kind=kind AND subject_id=identity;
        RETURN '{}'::jsonb;
    END IF;
    actor:=(proof->>'actor')::uuid;
    IF proof->>'worker' IS DISTINCT FROM 'false'
      OR current_setting('lodge.principal_kind',true) IS DISTINCT FROM 'user'
      OR current_setting('lodge.principal_id',true) IS DISTINCT FROM actor::text
      OR nullif(current_setting('lodge.tenant_id',true),'')::uuid IS DISTINCT FROM tenant
      OR NOT lodge_private.transfer_principal_current(project) THEN
        RAISE EXCEPTION 'Current serving reader required' USING ERRCODE='42501'; END IF;
    IF command='register' THEN
        IF saved.subject_id IS NOT NULL THEN RETURN '{}'::jsonb; END IF;
        IF NOT coalesce((subject->>'fresh')::boolean,false) OR actor IS DISTINCT FROM (body->>'actor')::uuid
          OR p_data IS NULL THEN
            RAISE EXCEPTION 'Original serving admission missing' USING ERRCODE='55000'; END IF;
        data:=p_data::jsonb; sources:=data->'sources'; targets:=data->'targets';
        operation_id:=(data->>'operation_run_id')::uuid;
        IF data ? 'schema_markings' THEN
            IF jsonb_typeof(data->'schema_markings') IS DISTINCT FROM 'array'
              OR jsonb_typeof(data->'has_schema_inputs') IS DISTINCT FROM 'boolean' THEN
                RAISE EXCEPTION 'Canonical model schema evidence required' USING ERRCODE='42501'; END IF;
            schema_keys:=ARRAY(SELECT DISTINCT value::uuid
                FROM jsonb_array_elements_text(data->'schema_markings'));
        END IF;
        IF jsonb_typeof(sources)<>'array' OR jsonb_typeof(targets)<>'array'
          OR (kind='deployment' AND (sources<>'[]'::jsonb OR targets<>'[]'::jsonb)) THEN
            RAISE EXCEPTION 'Invalid serving source evidence' USING ERRCODE='42501'; END IF;
        IF operation_id IS NOT NULL AND (kind<>'inference'
          OR body->>'idempotency_key' IS DISTINCT FROM 'ontology-operation:'||operation_id::text
          OR NOT EXISTS(SELECT 1 FROM public.ontology_operation_runs r
            WHERE r.id=operation_id AND r.project_id=project
              AND r.tenant_id IS NOT DISTINCT FROM tenant
              AND r.project_branch_id IS NOT DISTINCT FROM branch AND r.status='executing'
              AND coalesce(r.approved_by,r.executed_by,r.proposed_by)=actor)) THEN
            RAISE EXCEPTION 'Exact executing operation required' USING ERRCODE='42501'; END IF;
        SELECT * INTO version_saved FROM lodge_private.model_snapshot_receipts
            WHERE subject_kind='version' AND subject_id=(body->>'version')::uuid;
        IF version_saved.captured_at IS NULL OR version_saved.project_id<>project
          OR version_saved.tenant_id IS DISTINCT FROM tenant
          OR version_saved.branch_id IS DISTINCT FROM branch
          OR version_saved.digest IS DISTINCT FROM lodge_private.model_version_digest(version_saved.subject_id) THEN
            RAISE EXCEPTION 'Original model version evidence missing' USING ERRCODE='55000'; END IF;
        evidence:=lodge_private.model_source_evidence(project,tenant,actor,sources);
        reads:=version_saved.read_tuples||ARRAY(
            SELECT value::uuid FROM jsonb_array_elements_text(evidence->'read_tuples'))||ARRAY(
            SELECT value::uuid FROM jsonb_array_elements_text(data->'read_tuples'));
        exports:=version_saved.export_tuples||ARRAY(
            SELECT value::uuid FROM jsonb_array_elements_text(evidence->'export_tuples'))||ARRAY(
            SELECT value::uuid FROM jsonb_array_elements_text(data->'export_tuples'));
        IF EXISTS(SELECT 1 FROM unnest(reads||exports) required(id) WHERE NOT EXISTS(
            SELECT 1 FROM public.access_tuples t WHERE t.project_id=project AND t.id=required.id))
          OR EXISTS(SELECT 1 FROM unnest(reads) needed(id) WHERE NOT EXISTS(
            SELECT 1 FROM public.principal_visible_tuples v WHERE v.project_id=project
              AND v.principal_kind='user' AND v.principal_id=actor::text AND v.tuple_id=needed.id)) THEN
            RAISE EXCEPTION 'Serving inputs are unavailable' USING ERRCODE='42501'; END IF;
        IF schema_keys IS NOT NULL AND (EXISTS(SELECT 1 FROM unnest(schema_keys) required(id)
            WHERE NOT EXISTS(SELECT 1 FROM public.access_keys key
                JOIN public.access_dimensions dimension ON dimension.id=key.dimension_id
                WHERE key.id=required.id AND key.project_id=project AND dimension.kind='marking'))
          OR NOT lodge_private.tuple_allows(project,'[]',schema_keys,'user',actor::text)) THEN
            RAISE EXCEPTION 'Model schema access withdrawn' USING ERRCODE='42501'; END IF;
        INSERT INTO lodge_private.model_serving_intents(subject_kind,subject_id,project_id,tenant_id,
            branch_id,actor_id,model_version_id,operation_run_id,digest,sources,targets,read_tuples,export_tuples,schema_markings)
        VALUES(kind,identity,project,tenant,branch,actor,(body->>'version')::uuid,
            operation_id,subject->>'digest',sources,targets,reads,exports,schema_keys);
        RETURN '{}'::jsonb;
    END IF;
    IF saved.subject_id IS NULL THEN
        RAISE EXCEPTION 'Original serving intent missing' USING ERRCODE='55000'; END IF;
    IF kind='inference' AND EXISTS(SELECT 1 FROM public.model_inference_requests r
        WHERE r.id=identity AND r.status='succeeded') THEN
        IF saved.output_digest IS NULL THEN
            RAISE EXCEPTION 'Original inference output evidence missing' USING ERRCODE='55000'; END IF;
        IF saved.output_digest IS DISTINCT FROM subject->>'output_digest' THEN
            RAISE EXCEPTION 'Inference output changed after completion' USING ERRCODE='42501'; END IF;
    END IF;
    IF command NOT IN ('require','protect','capture_use') THEN
        RAISE EXCEPTION 'Invalid serving command' USING ERRCODE='42501'; END IF;
    IF command='capture_use' THEN
        data:=p_data::jsonb;
        IF jsonb_typeof(data) IS DISTINCT FROM 'object'
          OR NOT (data ?& ARRAY['read_tuples','export_tuples','schema_markings','has_schema_inputs','capture_use'])
          OR data-ARRAY['read_tuples','export_tuples','schema_markings','has_schema_inputs','capture_use']<>'{}'::jsonb
          OR jsonb_typeof(data->'read_tuples') IS DISTINCT FROM 'array'
          OR jsonb_typeof(data->'export_tuples') IS DISTINCT FROM 'array'
          OR jsonb_typeof(data->'capture_use') IS DISTINCT FROM 'object'
          OR NOT ((data->'capture_use') ?& ARRAY['input_sha256','model_version_id','deployment_id','routing_state'])
          OR (data->'capture_use')-ARRAY['input_sha256','model_version_id','deployment_id','routing_state']<>'{}'::jsonb THEN
            RAISE EXCEPTION 'Complete current inference handoff evidence required' USING ERRCODE='42501'; END IF;
    END IF;
    IF saved.schema_markings IS NULL AND (
        (command='require' AND p_data IS NULL)
        OR (command='protect' AND p_data IS NOT NULL
            AND p_data::jsonb-ARRAY['read_tuples','export_tuples']='{}'::jsonb
            AND jsonb_typeof(p_data::jsonb->'read_tuples')='array'
            AND jsonb_typeof(p_data::jsonb->'export_tuples')='array')) THEN
        schema_keys:='{}';
    ELSE
        data:=p_data::jsonb;
        IF p_data IS NULL OR jsonb_typeof(data->'schema_markings') IS DISTINCT FROM 'array'
          OR jsonb_typeof(data->'has_schema_inputs') IS DISTINCT FROM 'boolean' THEN
            RAISE EXCEPTION 'Current model schema evidence required; create a new request'
                USING ERRCODE='55000'; END IF;
        IF saved.schema_markings IS NULL AND (
            data->'has_schema_inputs' IS DISTINCT FROM 'false'::jsonb
            OR jsonb_array_length(data->'schema_markings')<>0
            OR EXISTS(SELECT 1 FROM jsonb_array_elements(saved.sources) source
                WHERE source->>'asset_kind'='datatable')) THEN
            RAISE EXCEPTION 'Original model schema evidence missing; create a new request'
                USING ERRCODE='55000'; END IF;
        schema_keys:=ARRAY(SELECT DISTINCT key FROM unnest(coalesce(saved.schema_markings,'{}')
            ||ARRAY(SELECT value::uuid FROM jsonb_array_elements_text(data->'schema_markings'))) key);
    END IF; -- schema preparation compatibility
    IF schema_keys IS NOT NULL AND (EXISTS(SELECT 1 FROM unnest(schema_keys) required(id)
        WHERE NOT EXISTS(SELECT 1 FROM public.access_keys key
        JOIN public.access_dimensions dimension ON dimension.id=key.dimension_id
        WHERE key.id=required.id AND key.project_id=project AND dimension.kind='marking'))
      OR NOT lodge_private.tuple_allows(project,'[]',schema_keys,'user',actor::text)) THEN
        RAISE EXCEPTION 'Model schema access withdrawn' USING ERRCODE='42501'; END IF;
    evidence:=lodge_private.model_source_evidence(project,tenant,actor,saved.sources);
    reads:=saved.read_tuples||ARRAY(
        SELECT value::uuid FROM jsonb_array_elements_text(evidence->'read_tuples'));
    exports:=saved.export_tuples||ARRAY(
        SELECT value::uuid FROM jsonb_array_elements_text(evidence->'export_tuples'));
    IF command IN ('protect','capture_use') THEN
        IF p_data IS NULL THEN RAISE EXCEPTION 'Current inference floors required' USING ERRCODE='42501'; END IF;
        data:=p_data::jsonb;
        reads:=reads||ARRAY(SELECT value::uuid FROM jsonb_array_elements_text(data->'read_tuples'));
        exports:=exports||ARRAY(SELECT value::uuid FROM jsonb_array_elements_text(data->'export_tuples'));
        IF EXISTS(SELECT 1 FROM unnest(reads||exports) required(id) WHERE NOT EXISTS(
            SELECT 1 FROM public.access_tuples t WHERE t.project_id=project AND t.id=required.id)) THEN
            RAISE EXCEPTION 'Inference floor belongs to another project' USING ERRCODE='42501'; END IF;
    END IF;
    IF EXISTS(SELECT 1 FROM unnest(reads) needed(id) WHERE NOT EXISTS(
        SELECT 1 FROM public.principal_visible_tuples v WHERE v.project_id=project
          AND v.principal_kind='user' AND v.principal_id=actor::text AND v.tuple_id=needed.id)) THEN
        RAISE EXCEPTION 'Original inference input access withdrawn' USING ERRCODE='42501'; END IF;
    IF command='capture_use' THEN
        data:=p_data::jsonb;
        use_state:=data #> '{capture_use,routing_state}';
        IF kind<>'inference' OR saved.actor_id IS DISTINCT FROM actor
          OR inference.requested_by IS DISTINCT FROM actor OR inference.status IS DISTINCT FROM 'running'
          OR inference.completed_at IS NOT NULL OR inference.routing_state ? 'cancel_requested_at'
          OR jsonb_typeof(use_state) IS DISTINCT FROM 'object'
          OR inference.routing_state IS DISTINCT FROM use_state
          OR data #>> '{capture_use,input_sha256}' IS DISTINCT FROM inference.input_sha256
          OR data #>> '{capture_use,model_version_id}' IS DISTINCT FROM inference.model_version_id::text
          OR data #>> '{capture_use,deployment_id}' IS DISTINCT FROM inference.deployment_id::text
          OR NOT EXISTS(SELECT 1 FROM public.model_deployments deployment
              JOIN public.model_serving_profiles profile ON profile.id=deployment.serving_profile_id
              WHERE deployment.id=inference.deployment_id AND deployment.status='ready'
                AND deployment.model_version_id=inference.model_version_id AND profile.enabled
                AND inference.started_at+make_interval(secs=>profile.request_timeout_seconds)>clock_timestamp()) THEN
            RAISE EXCEPTION 'Exact active inference handoff required' USING ERRCODE='42501'; END IF;
        IF ((use_state->>'route'='azure_container_apps' AND use_state->>'phase'='azure_started'
              AND (use_state->>'azure_started_at')::timestamptz BETWEEN inference.started_at AND clock_timestamp())
          OR (use_state->>'route'='runner' AND use_state->>'phase'='claimed'
              AND use_state->>'lease_token_sha256' ~ '^[0-9a-f]{64}$'
              AND use_state->>'claimed_input_sha256' ~ '^[0-9a-f]{64}$'
              AND (use_state->>'claimed_at')::timestamptz BETWEEN inference.started_at AND clock_timestamp()
              AND (use_state->>'claim_deadline')::timestamptz>clock_timestamp()
              AND (use_state->>'lease_expires_at')::timestamptz>clock_timestamp()
              AND (use_state->>'lease_expires_at')::timestamptz<=(use_state->>'deadline')::timestamptz
              AND EXISTS(SELECT 1 FROM public.model_compute_runners runner
                  WHERE runner.id=(use_state->>'runner_id')::uuid AND runner.enabled
                    AND runner.tenant_id IS NOT DISTINCT FROM tenant))) IS NOT TRUE THEN
            RAISE EXCEPTION 'Current provider attempt or runner lease required' USING ERRCODE='42501'; END IF;
        UPDATE lodge_private.model_serving_intents SET
            read_tuples=ARRAY(SELECT DISTINCT value FROM unnest(read_tuples||reads) value),
            export_tuples=ARRAY(SELECT DISTINCT value FROM unnest(export_tuples||exports) value),
            schema_markings=CASE WHEN schema_markings IS NULL THEN NULL ELSE
                ARRAY(SELECT DISTINCT value FROM unnest(schema_markings||schema_keys) value) END
            WHERE subject_kind=kind AND subject_id=identity;
    END IF;
    IF command='protect' THEN
        IF kind<>'inference' OR actor<>saved.actor_id THEN
            RAISE EXCEPTION 'Exact inference producer required' USING ERRCODE='42501'; END IF;
        IF cardinality(schema_keys)>0 THEN
            schema_tuple:=public.lodge_intern_access_tuple(project,'[]',schema_keys);
            reads:=array_append(reads,schema_tuple); exports:=array_append(exports,schema_tuple);
        END IF;
        read_floor:=public.lodge_combine_access_tuples(project,reads);
        export_floor:=public.lodge_combine_access_tuples(project,exports);
        FOR target IN SELECT value FROM jsonb_array_elements(saved.targets) LOOP
            IF target->>'asset_kind'<>'entity' OR jsonb_typeof(target->'properties')<>'array'
              OR jsonb_array_length(target->'properties')=0 THEN
                RAISE EXCEPTION 'Exact produced properties required' USING ERRCODE='42501'; END IF;
            SELECT array_agg(value) INTO properties FROM jsonb_array_elements_text(target->'properties');
            PERFORM public.lodge_admitted_tuple_evidence(project,'entity',(target->>'asset_id')::uuid,'write',properties);
            logical_id:=lodge_private.logical_access_target(project,'entity',(target->>'asset_id')::uuid);
            FOREACH property IN ARRAY properties LOOP
                IF read_floor IS NOT NULL THEN
                    INSERT INTO public.access_requirement_contributions(tenant_id,project_id,target_kind,
                        target_id,property_name,source_kind,source_id,tuple_id)
                    VALUES(tenant,project,'entity',logical_id,property,'direct',identity,read_floor)
                    ON CONFLICT DO NOTHING;
                END IF;
                IF export_floor IS NOT NULL THEN
                    INSERT INTO lodge_private.operation_rule_contributions(project_id,target_kind,target_id,
                        operation,property_name,source_kind,source_id,tuple_id)
                    VALUES(project,'entity',logical_id,'export',property,'copy',identity,export_floor)
                    ON CONFLICT DO NOTHING;
                END IF;
            END LOOP;
        END LOOP;
    END IF;
    RETURN jsonb_build_object('read_tuples',to_jsonb(reads),'export_tuples',to_jsonb(exports),
        'schema_markings',to_jsonb(schema_keys));
END
$fn$;
