-- Qualification control uses the existing run lifecycle; evidence remains private.
CREATE TABLE public.model_qualification_runs (
    id uuid PRIMARY KEY, created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    tenant_id uuid, project_id uuid NOT NULL REFERENCES public.projects(id) ON DELETE CASCADE,
    deployment_id uuid NOT NULL, model_version_id uuid NOT NULL,
    requested_by uuid REFERENCES public.users(id) ON DELETE SET NULL,
    certification_file_id uuid NOT NULL, certification_sha256 varchar(64) NOT NULL,
    retry_of_id uuid, retry_key uuid,
    status varchar(32) NOT NULL DEFAULT 'queued' CHECK(status IN
        ('queued','running','stalled','completed','failed','cancelled')),
    stage text NOT NULL DEFAULT 'queued', error text,
    started_at timestamptz, completed_at timestamptz, cancel_requested_at timestamptz,
    cancel_requested_by uuid REFERENCES public.users(id) ON DELETE SET NULL,
    result_sha256 varchar(64), result_size_bytes bigint,
    stage_units_done bigint NOT NULL DEFAULT 0, stage_units_total bigint,
    lease_token uuid, lease_expires_at timestamptz, heartbeat_at timestamptz, progress_at timestamptz,
    deadline_at timestamptz, first_claimed_at timestamptz, last_dispatched_at timestamptz,
    dispatch_expires_at timestamptz, dispatch_count integer NOT NULL DEFAULT 0,
    attempt_count integer NOT NULL DEFAULT 0, work_units_done bigint NOT NULL DEFAULT 0,
    work_units_total bigint, failure_kind varchar(32), blocked_reason varchar(200)
);
CREATE INDEX ix_model_qualification_runs_run_lease_active
    ON public.model_qualification_runs(lease_expires_at) WHERE status IN ('queued','running','stalled');
CREATE INDEX ix_model_qualification_runs_run_dispatch_active
    ON public.model_qualification_runs(dispatch_expires_at) WHERE status='queued';
ALTER TABLE public.model_qualification_runs ENABLE ROW LEVEL SECURITY;
CREATE POLICY qualification_read ON public.model_qualification_runs AS RESTRICTIVE FOR SELECT USING(
    current_setting('lodge.principal_kind',true)='user' AND EXISTS(SELECT 1 FROM public.users u
      WHERE u.id=nullif(current_setting('lodge.principal_id',true),'')::uuid
        AND u.is_active AND u.is_admin AND u.tenant_id IS NULL AND NOT u.force_password_change));
CREATE POLICY qualification_no_insert ON public.model_qualification_runs AS RESTRICTIVE
    FOR INSERT WITH CHECK(false);
CREATE POLICY qualification_no_update ON public.model_qualification_runs AS RESTRICTIVE
    FOR UPDATE USING(false);
CREATE POLICY qualification_no_delete ON public.model_qualification_runs AS RESTRICTIVE
    FOR DELETE USING(false);

CREATE TABLE lodge_private.model_qualification_receipts (
    job_id uuid PRIMARY KEY REFERENCES public.model_qualification_runs(id) ON DELETE CASCADE,
    request jsonb NOT NULL, provider_pin jsonb NOT NULL, version_digest text NOT NULL,
    request_digest text NOT NULL UNIQUE, sources jsonb NOT NULL DEFAULT '{}',
    model_reads uuid[] NOT NULL DEFAULT '{}', model_exports uuid[] NOT NULL DEFAULT '{}',
    completion jsonb, result_json text, terminal_error_json text
);
REVOKE ALL ON lodge_private.model_qualification_receipts FROM PUBLIC;

CREATE FUNCTION lodge_private.model_qualification_request(p_id uuid) RETURNS jsonb
LANGUAGE sql STABLE SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT jsonb_build_object('id',id,'tenant_id',tenant_id,'project_id',project_id,
        'deployment_id',deployment_id,'model_version_id',model_version_id,'requested_by',requested_by,
        'certification_file_id',certification_file_id,'certification_sha256',certification_sha256,
        'retry_of_id',retry_of_id,'retry_key',retry_key,'created_at',created_at,'deadline_at',deadline_at)
    FROM public.model_qualification_runs WHERE id=p_id
$fn$;

CREATE FUNCTION lodge_private.model_qualification_provider(p_id uuid) RETURNS jsonb
LANGUAGE sql STABLE SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT jsonb_build_object('id',id,'tenant_id',tenant_id,'project_id',project_id,
      'branch_id',project_branch_id,'model_id',model_id,'model_version_id',model_version_id,
      'model_release_id',model_release_id,'serving_profile_id',serving_profile_id,
      'inference_policy_id',inference_policy_id,'provider_fqdn',provider_fqdn,
      'provider_app_name',provider_app_name,'provider_resource_id',provider_resource_id,
      'region',region,'serving_manifest_key',serving_manifest_key,
      'serving_manifest_sha256',serving_manifest_sha256)
    FROM public.model_deployments WHERE id=p_id
$fn$;

CREATE FUNCTION lodge_private.require_model_qualification_request(p_id uuid,p_actor uuid)
RETURNS public.model_qualification_runs LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE job public.model_qualification_runs%ROWTYPE; saved lodge_private.model_qualification_receipts%ROWTYPE;
BEGIN
    SELECT * INTO job FROM public.model_qualification_runs WHERE id=p_id;
    SELECT * INTO saved FROM lodge_private.model_qualification_receipts WHERE job_id=p_id;
    IF job.id IS NULL OR saved.job_id IS NULL OR job.requested_by IS DISTINCT FROM p_actor
      OR saved.request IS DISTINCT FROM lodge_private.model_qualification_request(p_id)
      OR NOT EXISTS(SELECT 1 FROM public.users WHERE id=p_actor AND is_active AND is_admin
          AND tenant_id IS NULL AND NOT force_password_change) THEN
        RAISE EXCEPTION 'The original qualification authority or request changed' USING ERRCODE='42501'; END IF;
    RETURN job;
END
$fn$;

CREATE FUNCTION lodge_private.require_model_qualification(p_id uuid,p_actor uuid)
RETURNS public.model_qualification_runs LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE job public.model_qualification_runs%ROWTYPE; saved lodge_private.model_qualification_receipts%ROWTYPE;
BEGIN
    job:=lodge_private.require_model_qualification_request(p_id,p_actor);
    SELECT * INTO saved FROM lodge_private.model_qualification_receipts WHERE job_id=p_id;
    IF saved.provider_pin IS DISTINCT FROM lodge_private.model_qualification_provider(job.deployment_id)
      OR saved.version_digest IS DISTINCT FROM lodge_private.model_version_digest(job.model_version_id) THEN
        RAISE EXCEPTION 'The pinned qualification provider changed' USING ERRCODE='42501'; END IF;
    RETURN job;
END
$fn$;

CREATE FUNCTION lodge_private.model_qualification_file(p_job uuid,p_actor uuid,p_file uuid,p_sha text,
    p_capture boolean) RETURNS void LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE job public.model_qualification_runs%ROWTYPE; f public.files%ROWTYPE; saved jsonb; entry jsonb;
    floors uuid[]; required uuid[]; previous_tenant text:=current_setting('lodge.tenant_id',true);
    previous_kind text:=current_setting('lodge.principal_kind',true);
    previous_actor text:=current_setting('lodge.principal_id',true);
BEGIN
    job:=lodge_private.require_model_qualification(p_job,p_actor);
    PERFORM pg_advisory_xact_lock(hashtextextended(job.project_id::text,1963));
    PERFORM lodge_private.model_qualification_model(p_job,p_actor,p_capture);
    SELECT * INTO f FROM public.files WHERE id=p_file;
    IF f.id IS NULL OR f.project_id IS DISTINCT FROM job.project_id
      OR f.tenant_id IS DISTINCT FROM job.tenant_id OR f.project_branch_id IS NOT NULL
      OR f.deleted_at IS NOT NULL OR f.archived_at IS NOT NULL
      OR p_sha IS NULL OR p_sha !~ '^[0-9a-f]{64}$' THEN
        RAISE EXCEPTION 'Qualification source unavailable' USING ERRCODE='42501'; END IF;
    PERFORM set_config('lodge.tenant_id',coalesce(job.tenant_id::text,''),true);
    PERFORM set_config('lodge.principal_kind','user',true);
    PERFORM set_config('lodge.principal_id',p_actor::text,true);
    SELECT coalesce(array_agg(id),'{}') INTO floors
        FROM public.lodge_admitted_tuple_evidence(job.project_id,'file',p_file,'read',NULL) id;
    SELECT sources->p_file::text INTO saved FROM lodge_private.model_qualification_receipts WHERE job_id=p_job;
    entry:=jsonb_build_object('file_id',p_file,'sha256',p_sha,'blob_key',f.blob_key,
        'size_bytes',f.size_bytes,'content_hash',f.content_hash);
    IF saved IS NOT NULL AND saved-'floors' IS DISTINCT FROM entry THEN
        RAISE EXCEPTION 'Qualification source identity changed' USING ERRCODE='42501'; END IF;
    required:=ARRAY(SELECT DISTINCT id FROM unnest(floors||ARRAY(
        SELECT value::uuid FROM jsonb_array_elements_text(coalesce(saved->'floors','[]')))) id);
    IF EXISTS(SELECT 1 FROM unnest(required) needed(id) WHERE NOT EXISTS(
        SELECT 1 FROM public.principal_visible_tuples v WHERE v.project_id=job.project_id
          AND v.principal_kind='user' AND v.principal_id=p_actor::text AND v.tuple_id=needed.id)) THEN
        RAISE EXCEPTION 'Original qualification source access withdrawn' USING ERRCODE='42501'; END IF;
    IF NOT p_capture AND saved IS NULL THEN
        RAISE EXCEPTION 'Qualification source was never captured' USING ERRCODE='42501'; END IF;
    IF p_capture THEN
        UPDATE lodge_private.model_qualification_receipts SET sources=jsonb_set(sources,
            ARRAY[p_file::text],entry||jsonb_build_object('floors',to_jsonb(required))) WHERE job_id=p_job;
    END IF;
    PERFORM set_config('lodge.tenant_id',coalesce(previous_tenant,''),true);
    PERFORM set_config('lodge.principal_kind',coalesce(previous_kind,''),true);
    PERFORM set_config('lodge.principal_id',coalesce(previous_actor,''),true);
END
$fn$;

CREATE FUNCTION lodge_private.model_qualification_model(p_job uuid,p_actor uuid,p_capture boolean)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE job public.model_qualification_runs%ROWTYPE; saved lodge_private.model_qualification_receipts%ROWTYPE;
    original lodge_private.model_snapshot_receipts%ROWTYPE; evidence jsonb; reads uuid[]; exports uuid[];
    model_id uuid; previous_tenant text:=current_setting('lodge.tenant_id',true);
    previous_kind text:=current_setting('lodge.principal_kind',true);
    previous_actor text:=current_setting('lodge.principal_id',true);
BEGIN
    job:=lodge_private.require_model_qualification(p_job,p_actor);
    PERFORM pg_advisory_xact_lock(hashtextextended(job.project_id::text,1963));
    SELECT * INTO saved FROM lodge_private.model_qualification_receipts WHERE job_id=p_job;
    SELECT v.model_id INTO model_id FROM public.model_versions v WHERE v.id=job.model_version_id;
    SELECT * INTO original FROM lodge_private.model_snapshot_receipts
        WHERE subject_kind='version' AND subject_id=job.model_version_id;
    IF original.captured_at IS NULL OR original.project_id IS DISTINCT FROM job.project_id
      OR original.tenant_id IS DISTINCT FROM job.tenant_id OR original.branch_id IS NOT NULL
      OR original.digest IS DISTINCT FROM saved.version_digest
      OR cardinality(original.input_runs) IS DISTINCT FROM 0
      OR original.sources IS DISTINCT FROM jsonb_build_array(
          jsonb_build_object('asset_kind','model','asset_id',model_id)) THEN
        RAISE EXCEPTION 'Only exact original public-weight provenance can be shared' USING ERRCODE='42501'; END IF;
    PERFORM set_config('lodge.tenant_id',coalesce(job.tenant_id::text,''),true);
    PERFORM set_config('lodge.principal_kind','user',true);
    PERFORM set_config('lodge.principal_id',p_actor::text,true);
    evidence:=lodge_private.model_source_evidence(job.project_id,job.tenant_id,p_actor,original.sources);
    reads:=ARRAY(SELECT DISTINCT id FROM unnest(saved.model_reads||original.read_tuples||ARRAY(
        SELECT value::uuid FROM jsonb_array_elements_text(evidence->'read_tuples'))) id);
    exports:=ARRAY(SELECT DISTINCT id FROM unnest(saved.model_exports||original.export_tuples||ARRAY(
        SELECT value::uuid FROM jsonb_array_elements_text(evidence->'export_tuples'))) id);
    IF EXISTS(SELECT 1 FROM unnest(reads||exports) required(id) WHERE NOT EXISTS(
        SELECT 1 FROM public.principal_visible_tuples v WHERE v.project_id=job.project_id
          AND v.principal_kind='user' AND v.principal_id=p_actor::text AND v.tuple_id=required.id)) THEN
        RAISE EXCEPTION 'Original qualification model source access withdrawn' USING ERRCODE='42501'; END IF;
    IF p_capture THEN
        UPDATE lodge_private.model_qualification_receipts SET model_reads=reads,model_exports=exports WHERE job_id=p_job;
    END IF;
    PERFORM set_config('lodge.tenant_id',coalesce(previous_tenant,''),true);
    PERFORM set_config('lodge.principal_kind',coalesce(previous_kind,''),true);
    PERFORM set_config('lodge.principal_id',coalesce(previous_actor,''),true);
END
$fn$;

CREATE FUNCTION lodge_private.model_qualification_publication(p_job uuid,p_actor uuid)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE job public.model_qualification_runs%ROWTYPE; saved lodge_private.model_qualification_receipts%ROWTYPE;
    source jsonb;
BEGIN
    job:=lodge_private.require_model_qualification(p_job,p_actor);
    SELECT * INTO saved FROM lodge_private.model_qualification_receipts WHERE job_id=p_job;
    IF job.status<>'completed' OR job.cancel_requested_at IS NOT NULL OR job.lease_token IS NOT NULL
      OR saved.completion IS NULL OR saved.completion->>'lease_token' IS NULL
      OR saved.result_json IS NULL
      OR job.result_sha256 IS DISTINCT FROM saved.completion->>'result_sha256'
      OR job.result_size_bytes IS DISTINCT FROM (saved.completion->>'result_size_bytes')::bigint
      OR job.result_sha256 IS DISTINCT FROM encode(public.digest(convert_to(saved.result_json,'UTF8'),'sha256'),'hex')
      OR job.result_size_bytes IS DISTINCT FROM octet_length(convert_to(saved.result_json,'UTF8'))::bigint
      OR job.completed_at IS DISTINCT FROM (saved.completion->>'completed_at')::timestamptz
      OR NOT (saved.sources ? job.certification_file_id::text) THEN
        RAISE EXCEPTION 'Completed sealed qualification required' USING ERRCODE='55000'; END IF;
    FOR source IN SELECT value FROM jsonb_each(saved.sources) LOOP
        PERFORM lodge_private.model_qualification_file(p_job,p_actor,
            (source->>'file_id')::uuid,source->>'sha256',false);
    END LOOP;
    RETURN saved.completion->'publication_data';
END
$fn$;

CREATE FUNCTION public.lodge_model_qualification(p_proof text,p_signature text,p_data text)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE proof jsonb; data jsonb; actor uuid; identifier uuid; command text; worker boolean;
    job public.model_qualification_runs%ROWTYPE; d public.model_deployments%ROWTYPE;
    v public.model_versions%ROWTYPE; saved lodge_private.model_qualification_receipts%ROWTYPE;
    fingerprint text; source jsonb; actual jsonb; finished timestamptz;
    retry_of uuid; retry_key uuid; retained_sources jsonb:='{}';
    retained_reads uuid[]:='{}'; retained_exports uuid[]:='{}';
BEGIN
    proof:=lodge_private.verify_auth_assertion(p_proof,p_signature,'lodge-db:model-qualification');
    IF proof-ARRAY['v','aud','iat','exp','nonce','actor','command','worker','transaction','backend','data_sha256']<>'{}'::jsonb
      OR NOT proof ?& ARRAY['actor','command','worker','transaction','backend','data_sha256']
      OR jsonb_typeof(proof->'worker') IS DISTINCT FROM 'boolean'
      OR proof->>'transaction' IS DISTINCT FROM pg_current_xact_id()::text
      OR (proof->>'backend')::integer IS DISTINCT FROM pg_backend_pid()
      OR proof->>'data_sha256' IS DISTINCT FROM encode(public.digest(convert_to(p_data,'UTF8'),'sha256'),'hex') THEN
        RAISE EXCEPTION 'Invalid qualification command' USING ERRCODE='42501'; END IF;
    data:=p_data::jsonb; command:=proof->>'command'; worker:=(proof->>'worker')::boolean;
    IF jsonb_typeof(data) IS DISTINCT FROM 'object' OR jsonb_typeof(data->'id') IS DISTINCT FROM 'string' THEN
        RAISE EXCEPTION 'Exact qualification command required' USING ERRCODE='42501'; END IF;
    actor:=(proof->>'actor')::uuid; identifier:=(data->>'id')::uuid;
    IF worker AND NOT EXISTS(SELECT 1 FROM pg_roles r JOIN pg_class c
        ON c.oid='public.model_qualification_runs'::regclass
        WHERE r.rolname=coalesce(nullif(current_setting('role',true),'none'),session_user)
          AND (r.rolsuper OR r.rolbypassrls OR pg_has_role(r.oid,c.relowner,'USAGE'))) THEN
        RAISE EXCEPTION 'Qualification worker control connection required' USING ERRCODE='42501'; END IF;
    IF NOT worker AND (current_setting('lodge.principal_kind',true) IS DISTINCT FROM 'user'
      OR current_setting('lodge.principal_id',true) IS DISTINCT FROM actor::text) THEN
        RAISE EXCEPTION 'Actual qualification publisher required' USING ERRCODE='42501'; END IF;
    IF command='failure' THEN
        IF NOT worker OR data-ARRAY['id','lease_token','message_json','failure_kind']<>'{}'::jsonb
          OR NOT data ?& ARRAY['id','lease_token','message_json','failure_kind']
          OR jsonb_typeof(data->'lease_token') IS DISTINCT FROM 'string'
          OR jsonb_typeof(data->'message_json') IS DISTINCT FROM 'string'
          OR jsonb_typeof(data->'failure_kind') IS DISTINCT FROM 'string'
          OR data->>'failure_kind' NOT IN ('error','deadline_exceeded','attempt_cap_exceeded','interrupted','abandoned') THEN
            RAISE EXCEPTION 'Exact qualification failure required' USING ERRCODE='42501'; END IF;
        IF json_typeof((data->>'message_json')::json) IS DISTINCT FROM 'string' THEN
            RAISE EXCEPTION 'Lossless qualification error encoding required' USING ERRCODE='42501'; END IF;
        SELECT * INTO job FROM public.model_qualification_runs WHERE id=identifier FOR UPDATE;
        SELECT * INTO saved FROM lodge_private.model_qualification_receipts WHERE job_id=identifier;
        IF job.id IS NULL OR saved.job_id IS NULL OR job.status NOT IN ('running','stalled')
          OR job.lease_token IS NULL OR job.lease_token IS DISTINCT FROM (data->>'lease_token')::uuid
          OR saved.request->>'requested_by' IS DISTINCT FROM actor::text THEN
            RAISE EXCEPTION 'Owned qualification failure required' USING ERRCODE='P7501'; END IF;
        UPDATE lodge_private.model_qualification_receipts
            SET terminal_error_json=coalesce(terminal_error_json,data->>'message_json') WHERE job_id=identifier;
        RETURN '{}';
    END IF;
    IF NOT EXISTS(SELECT 1 FROM public.users WHERE id=actor AND is_active AND is_admin
        AND tenant_id IS NULL AND NOT force_password_change) THEN
        RAISE EXCEPTION 'Current system publisher required' USING ERRCODE='42501'; END IF;
    IF command IN ('enqueue','retry') THEN
        IF command='retry' THEN
            IF worker OR data-ARRAY['id','original_job_id','idempotency_key']<>'{}'::jsonb
              OR NOT data ?& ARRAY['id','original_job_id','idempotency_key']
              OR jsonb_typeof(data->'original_job_id') IS DISTINCT FROM 'string'
              OR jsonb_typeof(data->'idempotency_key') IS DISTINCT FROM 'string' THEN
                RAISE EXCEPTION 'Exact retry request required' USING ERRCODE='42501'; END IF;
            retry_of:=(data->>'original_job_id')::uuid; retry_key:=(data->>'idempotency_key')::uuid;
            job:=lodge_private.require_model_qualification(retry_of,actor);
            IF job.status NOT IN ('completed','failed','cancelled') THEN
                RAISE EXCEPTION 'An active qualification cannot be retried' USING ERRCODE='55000'; END IF;
            SELECT sources,model_reads,model_exports INTO retained_sources,retained_reads,retained_exports
                FROM lodge_private.model_qualification_receipts WHERE job_id=retry_of;
            FOR source IN SELECT value FROM jsonb_each(retained_sources) LOOP
                PERFORM lodge_private.model_qualification_file(retry_of,actor,
                    (source->>'file_id')::uuid,source->>'sha256',false);
            END LOOP;
            data:=jsonb_build_object('id',identifier,'deployment_id',job.deployment_id,
                'certification_file_id',job.certification_file_id,'certification_sha256',job.certification_sha256);
        END IF;
        IF worker OR data-ARRAY['id','deployment_id','certification_file_id','certification_sha256']<>'{}'::jsonb
          OR NOT data ?& ARRAY['id','deployment_id','certification_file_id','certification_sha256']
          OR jsonb_typeof(data->'deployment_id') IS DISTINCT FROM 'string'
          OR jsonb_typeof(data->'certification_file_id') IS DISTINCT FROM 'string'
          OR jsonb_typeof(data->'certification_sha256') IS DISTINCT FROM 'string'
          OR data->>'certification_sha256' !~ '^[0-9a-f]{64}$'
          OR nullif(current_setting('lodge.tenant_id',true),'') IS NOT NULL THEN
            RAISE EXCEPTION 'Exact qualification request required' USING ERRCODE='42501'; END IF;
        SELECT * INTO d FROM public.model_deployments WHERE id=(data->>'deployment_id')::uuid FOR SHARE;
        SELECT * INTO v FROM public.model_versions WHERE id=d.model_version_id;
        IF d.id IS NULL OR d.status<>'ready' OR d.project_branch_id IS NOT NULL OR v.id IS NULL
          OR v.project_id IS DISTINCT FROM d.project_id OR v.tenant_id IS DISTINCT FROM d.tenant_id
          OR v.project_branch_id IS NOT NULL OR v.model_id IS DISTINCT FROM d.model_id
          OR v.state<>'approved' OR v.source_kind<>'managed_import' OR v.retired_at IS NOT NULL THEN
            RAISE EXCEPTION 'Ready original Main provider required' USING ERRCODE='55000'; END IF;
        fingerprint:=encode(public.digest(convert_to(CASE WHEN retry_key IS NOT NULL
          THEN jsonb_build_object('actor',actor,'retry_key',retry_key)::text ELSE
            (data-'id'||jsonb_build_object('actor',actor,
                'provider',lodge_private.model_qualification_provider(d.id),
                'version',lodge_private.model_version_digest(v.id)))::text END,'UTF8'),'sha256'),'hex');
        PERFORM pg_advisory_xact_lock(hashtextextended(fingerprint,758));
        SELECT * INTO saved FROM lodge_private.model_qualification_receipts WHERE request_digest=fingerprint;
        IF saved.job_id IS NOT NULL THEN
            job:=lodge_private.require_model_qualification(saved.job_id,actor);
            IF job.retry_of_id IS DISTINCT FROM retry_of THEN
                RAISE EXCEPTION 'Retry key already belongs to another request' USING ERRCODE='55000'; END IF;
            RETURN jsonb_build_object('id',saved.job_id,'created',false);
        END IF;
        INSERT INTO public.model_qualification_runs(id,tenant_id,project_id,deployment_id,model_version_id,
            requested_by,certification_file_id,certification_sha256,deadline_at,retry_of_id,retry_key,
            last_dispatched_at,dispatch_expires_at,dispatch_count)
          VALUES(identifier,d.tenant_id,d.project_id,d.id,v.id,actor,(data->>'certification_file_id')::uuid,
            data->>'certification_sha256',clock_timestamp()+interval '2 hours',retry_of,retry_key,
            clock_timestamp(),clock_timestamp()+interval '2 minutes',1);
        INSERT INTO lodge_private.model_qualification_receipts(job_id,request,provider_pin,version_digest,
            request_digest,sources,model_reads,model_exports)
          VALUES(identifier,lodge_private.model_qualification_request(identifier),
            lodge_private.model_qualification_provider(d.id),lodge_private.model_version_digest(v.id),
            fingerprint,retained_sources,retained_reads,retained_exports);
        PERFORM lodge_private.model_qualification_file(identifier,actor,
            (data->>'certification_file_id')::uuid,data->>'certification_sha256',true);
        RETURN jsonb_build_object('id',identifier,'created',true);
    END IF;
    job:=lodge_private.require_model_qualification_request(identifier,actor);
    IF command='restore' THEN
        IF NOT worker OR data-ARRAY['id']<>'{}'::jsonb THEN
            RAISE EXCEPTION 'A sealed worker request required' USING ERRCODE='42501'; END IF;
        PERFORM lodge_private.require_model_qualification(identifier,actor);
        PERFORM lodge_private.model_qualification_model(identifier,actor,job.status IN ('running','stalled'));
        RETURN (SELECT jsonb_build_object('user_id',id,'email',email,'display_name',display_name,
            'is_admin',is_admin,'tenant_id',tenant_id) FROM public.users WHERE id=actor);
    ELSIF command='status' THEN
        IF data-ARRAY['id']<>'{}'::jsonb THEN RAISE EXCEPTION 'Exact status request required' USING ERRCODE='42501'; END IF;
        actual:=to_jsonb(job)-ARRAY['result_sha256','result_size_bytes'];
        BEGIN
            SELECT * INTO saved FROM lodge_private.model_qualification_receipts WHERE job_id=identifier;
            FOR source IN SELECT value FROM jsonb_each(saved.sources) LOOP
                PERFORM lodge_private.model_qualification_file(identifier,actor,
                    (source->>'file_id')::uuid,source->>'sha256',false);
            END LOOP;
            actual:=actual||jsonb_build_object('error_detail_json',saved.terminal_error_json);
        EXCEPTION WHEN insufficient_privilege THEN
            actual:=actual||jsonb_build_object('evidence_withheld',true,
                'stage','Qualification evidence unavailable','work_units_done',NULL,
                'work_units_total',NULL,'stage_units_done',NULL,'stage_units_total',NULL,
                'error_detail_json',NULL,'error_detail_withheld',saved.terminal_error_json IS NOT NULL);
        END;
        RETURN actual;
    ELSIF command='cancel' THEN
        IF worker OR data-ARRAY['id']<>'{}'::jsonb THEN RAISE EXCEPTION 'Exact cancellation required' USING ERRCODE='42501'; END IF;
        UPDATE public.model_qualification_runs SET cancel_requested_at=coalesce(cancel_requested_at,clock_timestamp()),
          cancel_requested_by=coalesce(cancel_requested_by,actor),
          status=CASE WHEN status='queued' AND lease_token IS NULL THEN 'cancelled' ELSE status END,
          stage=CASE WHEN status='queued' AND lease_token IS NULL THEN 'cancelled' ELSE stage END,
          completed_at=CASE WHEN status='queued' AND lease_token IS NULL THEN clock_timestamp() ELSE completed_at END
          WHERE id=identifier AND status IN ('queued','running','stalled');
        RETURN jsonb_build_object('id',identifier);
    ELSIF command='require' THEN
        IF worker OR data-ARRAY['id']<>'{}'::jsonb THEN RAISE EXCEPTION 'Exact publication request required' USING ERRCODE='42501'; END IF;
        RETURN lodge_private.model_qualification_publication(identifier,actor);
    END IF;
    IF command='source' THEN
        IF data-ARRAY['id','lease_token','file_id','sha256']<>'{}'::jsonb
          OR NOT data ?& ARRAY['id','lease_token','file_id','sha256']
          OR jsonb_typeof(data->'lease_token') IS DISTINCT FROM 'string'
          OR jsonb_typeof(data->'file_id') IS DISTINCT FROM 'string'
          OR jsonb_typeof(data->'sha256') IS DISTINCT FROM 'string'
          OR data->>'sha256' !~ '^[0-9a-f]{64}$' THEN
            RAISE EXCEPTION 'Exact source capture required' USING ERRCODE='42501'; END IF;
    ELSIF command='complete' THEN
        IF NOT worker OR data-ARRAY['id','lease_token','result_json','result_sha256','result_size_bytes',
            'publication_data','source_files']<>'{}'::jsonb
          OR NOT data ?& ARRAY['id','lease_token','result_json','result_sha256','result_size_bytes',
            'publication_data','source_files']
          OR jsonb_typeof(data->'lease_token') IS DISTINCT FROM 'string'
          OR jsonb_typeof(data->'result_json') IS DISTINCT FROM 'string'
          OR jsonb_typeof(data->'result_sha256') IS DISTINCT FROM 'string'
          OR jsonb_typeof(data->'result_size_bytes') IS DISTINCT FROM 'number'
          OR data->>'result_sha256' !~ '^[0-9a-f]{64}$'
          OR data->>'result_size_bytes' !~ '^[1-9][0-9]*$'
          OR jsonb_typeof(data->'publication_data') IS DISTINCT FROM 'object'
          OR jsonb_typeof(data->'source_files') IS DISTINCT FROM 'array' THEN
            RAISE EXCEPTION 'Complete qualification result required' USING ERRCODE='42501'; END IF;
        IF json_typeof((data->>'result_json')::json) IS DISTINCT FROM 'object'
          OR data->>'result_sha256' IS DISTINCT FROM encode(public.digest(
              convert_to(data->>'result_json','UTF8'),'sha256'),'hex')
          OR (data->>'result_size_bytes')::bigint IS DISTINCT FROM
              octet_length(convert_to(data->>'result_json','UTF8'))::bigint THEN
            RAISE EXCEPTION 'Exact complete qualification bytes required' USING ERRCODE='42501'; END IF;
        IF NOT (data->'publication_data') ?& ARRAY['specification','provider_identity','certification']
          OR (data->'publication_data')-ARRAY['specification','provider_identity','certification']<>'{}'::jsonb
          OR jsonb_typeof(data#>'{publication_data,specification}') IS DISTINCT FROM 'object'
          OR jsonb_typeof(data#>'{publication_data,provider_identity}') IS DISTINCT FROM 'object'
          OR jsonb_typeof(data#>'{publication_data,certification}') IS DISTINCT FROM 'object'
          OR NOT (data#>'{publication_data,certification}') ?&
              ARRAY['eligible','unavailable_reason','evidence_bundle_sha256','model_identity']
          OR jsonb_typeof(data#>'{publication_data,certification,evidence_bundle_sha256}') IS DISTINCT FROM 'string'
          OR jsonb_typeof(data#>'{publication_data,certification,model_identity}') IS DISTINCT FROM 'object'
          OR jsonb_typeof(data#>'{publication_data,certification,unavailable_reason}') NOT IN ('string','null') THEN
            RAISE EXCEPTION 'Exact public qualification summary required' USING ERRCODE='42501'; END IF;
    ELSE RAISE EXCEPTION 'Unknown qualification command' USING ERRCODE='42501'; END IF;
    SELECT * INTO job FROM public.model_qualification_runs WHERE id=identifier FOR UPDATE;
    IF job.cancel_requested_at IS NOT NULL THEN
        RAISE EXCEPTION 'Qualification cancelled' USING ERRCODE='P7502'; END IF;
    IF job.status NOT IN ('running','stalled') OR job.lease_token IS DISTINCT FROM (data->>'lease_token')::uuid
      OR job.lease_token IS NULL OR job.lease_expires_at IS NULL OR job.lease_expires_at<=clock_timestamp()
      OR job.deadline_at IS NULL OR job.deadline_at<=clock_timestamp() THEN
        RAISE EXCEPTION 'Live qualification lease required' USING ERRCODE='P7501'; END IF;
    IF command='source' THEN
        PERFORM lodge_private.model_qualification_file(identifier,actor,(data->>'file_id')::uuid,data->>'sha256',true);
        RETURN '{}';
    ELSIF command='complete' THEN
        IF data#>'{publication_data,specification}' IS DISTINCT FROM
            (SELECT (training_summary#>>'{managed_registration,specification}')::jsonb
                FROM public.model_versions WHERE id=job.model_version_id)
          OR data#>>'{publication_data,provider_identity,deployment_id}' IS DISTINCT FROM job.deployment_id::text
          OR data#>>'{publication_data,provider_identity,model_version_id}' IS DISTINCT FROM job.model_version_id::text
          OR jsonb_typeof(data#>'{publication_data,certification,eligible}') IS DISTINCT FROM 'boolean'
          OR data#>>'{publication_data,certification,evidence_bundle_sha256}' IS DISTINCT FROM job.certification_sha256 THEN
            RAISE EXCEPTION 'Exact qualification result identity required' USING ERRCODE='42501'; END IF;
        SELECT * INTO saved FROM lodge_private.model_qualification_receipts WHERE job_id=identifier;
        IF saved.terminal_error_json IS NOT NULL THEN
            RAISE EXCEPTION 'Failed qualification cannot complete' USING ERRCODE='55000'; END IF;
        SELECT coalesce(jsonb_agg(jsonb_build_object('file_id',value->'file_id','sha256',value->'sha256')
            ORDER BY value->>'file_id'),'[]') INTO actual FROM jsonb_each(saved.sources);
        IF actual IS DISTINCT FROM (SELECT coalesce(jsonb_agg(value ORDER BY value->>'file_id'),'[]')
            FROM jsonb_array_elements(data->'source_files')) THEN
            RAISE EXCEPTION 'Every consumed source must be sealed' USING ERRCODE='42501'; END IF;
        FOR source IN SELECT value FROM jsonb_each(saved.sources) LOOP
            PERFORM lodge_private.model_qualification_file(identifier,actor,
                (source->>'file_id')::uuid,source->>'sha256',false);
        END LOOP;
        finished:=clock_timestamp();
        UPDATE lodge_private.model_qualification_receipts
            SET result_json=data->>'result_json',
                completion=(data-ARRAY['id','result_json'])||jsonb_build_object('completed_at',finished)
            WHERE job_id=identifier;
        RETURN jsonb_build_object('id',identifier,'completed_at',finished);
    END IF;
    RAISE EXCEPTION 'Unknown qualification command' USING ERRCODE='42501';
END
$fn$;

REVOKE ALL ON FUNCTION lodge_private.model_qualification_request(uuid),
    lodge_private.model_qualification_provider(uuid),
    lodge_private.require_model_qualification_request(uuid,uuid),
    lodge_private.require_model_qualification(uuid,uuid),
    lodge_private.model_qualification_file(uuid,uuid,uuid,text,boolean),
    lodge_private.model_qualification_model(uuid,uuid,boolean),
    lodge_private.model_qualification_publication(uuid,uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.lodge_model_qualification(text,text,text) FROM PUBLIC;
DO $grant$
BEGIN
    IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='lodge_app') THEN
        GRANT SELECT ON public.model_qualification_runs TO lodge_app;
        GRANT EXECUTE ON FUNCTION public.lodge_model_qualification(text,text,text) TO lodge_app;
    END IF;
END
$grant$;
