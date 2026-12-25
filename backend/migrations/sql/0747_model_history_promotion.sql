-- Keep the complete original receipt when a governed merge changes ownership.
CREATE TABLE IF NOT EXISTS lodge_private.model_history_promotions (
    merge_run_id uuid NOT NULL,
    subject_kind text NOT NULL CHECK(subject_kind IN ('run','version')),
    subject_id uuid NOT NULL,
    project_id uuid NOT NULL,
    branch_id uuid NOT NULL,
    source_model_id uuid NOT NULL,
    target_model_id uuid NOT NULL,
    transaction_id text NOT NULL,
    backend_pid integer NOT NULL,
    original_receipt jsonb NOT NULL,
    original_row jsonb NOT NULL,
    expected_digest text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    finished_at timestamptz,
    PRIMARY KEY(merge_run_id,subject_kind,subject_id)
);
CREATE INDEX IF NOT EXISTS model_history_promotions_project ON lodge_private.model_history_promotions(project_id);
ALTER TABLE lodge_private.model_history_promotions ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON lodge_private.model_history_promotions FROM PUBLIC;

CREATE OR REPLACE FUNCTION lodge_private.model_promoted_digest(p_kind text,p_row jsonb,p_model uuid,p_task text)
RETURNS text LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT encode(public.digest(convert_to((CASE WHEN p_kind='run' THEN jsonb_build_array(
        p_row->'id',p_model,p_row->'project_id',p_row->'tenant_id',NULL,
        p_row->'requested_by',p_row->'run_kind',p_row->'input_bindings',p_row->'run_spec',
        p_row->'input_manifest_key',p_row->'input_manifest_sha256',p_row->'source_model_version_id',
        p_row->'output_prefix',p_task)
    ELSE jsonb_build_array(p_row->'id',p_model,p_row->'project_id',p_row->'tenant_id',NULL,
        p_row->'created_by',p_row->'runtime_kind',p_row->'source_kind',p_row->'training_run_id',
        p_row->'artifact_key',p_row->'artifact_sha256',p_row->'artifact_size_bytes',
        p_row->'manifest_key',p_row->'manifest_sha256',p_row->'environment_lock_key',
        p_row->'environment_lock_sha256',p_row->'input_schema',p_row->'output_schema',
        p_row->'metrics_summary',p_row->'training_summary',p_task) END)::text,'UTF8'),'sha256'),'hex')
$fn$;
REVOKE ALL ON FUNCTION lodge_private.model_promoted_digest(text,jsonb,uuid,text) FROM PUBLIC;

CREATE OR REPLACE FUNCTION lodge_promote_model_snapshot(p_proof text,p_signature text)
RETURNS integer LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE proof jsonb; job public.project_branch_merge_runs%ROWTYPE;
    source_model public.model_assets%ROWTYPE; target_model public.model_assets%ROWTYPE;
    receipt lodge_private.model_snapshot_receipts%ROWTYPE;
    promotion lodge_private.model_history_promotions%ROWTYPE;
    kind text; subject jsonb; phase text; before_digest text; after_digest text;
    model_source uuid; model_target uuid; branch uuid; count integer:=0; refs jsonb;
BEGIN
    proof:=lodge_private.verify_auth_assertion(p_proof,p_signature,'lodge-db:model-history-promotion');
    IF proof-ARRAY['v','aud','iat','exp','nonce','phase','run','lease','branch','source_model',
        'target_model','transaction','backend']<>'{}'::jsonb
      OR proof->>'transaction' IS DISTINCT FROM pg_current_xact_id()::text
      OR (proof->>'backend')::integer IS DISTINCT FROM pg_backend_pid() THEN
        RAISE EXCEPTION 'Exact model history promotion required' USING ERRCODE='42501'; END IF;
    phase:=proof->>'phase'; branch:=(proof->>'branch')::uuid;
    model_source:=(proof->>'source_model')::uuid; model_target:=(proof->>'target_model')::uuid;
    SELECT * INTO job FROM public.project_branch_merge_runs WHERE id=(proof->>'run')::uuid;
    IF job.id IS NULL OR job.action<>'merge' OR job.status<>'running' OR job.cancel_requested
      OR job.branch_id IS DISTINCT FROM branch OR job.lease_token IS DISTINCT FROM (proof->>'lease')::uuid
      OR job.lease_expires_at IS NULL OR job.lease_expires_at<=clock_timestamp() THEN
        RAISE EXCEPTION 'Current model merge lease required' USING ERRCODE='42501'; END IF;
    SELECT * INTO source_model FROM public.model_assets WHERE id=model_source FOR SHARE;
    SELECT * INTO target_model FROM public.model_assets WHERE id=model_target FOR SHARE;
    IF source_model.id IS NULL OR target_model.id IS NULL OR source_model.project_id<>job.project_id
      OR target_model.project_id<>job.project_id
      OR source_model.tenant_id IS DISTINCT FROM target_model.tenant_id
      OR target_model.tenant_id IS DISTINCT FROM job.tenant_id
      OR target_model.project_branch_id IS NOT NULL
      OR lodge_private.logical_access_target(job.project_id,'model',model_source)
         IS DISTINCT FROM lodge_private.logical_access_target(job.project_id,'model',model_target) THEN
        RAISE EXCEPTION 'Exact model merge identity required' USING ERRCODE='42501'; END IF;
    IF phase='begin' THEN
        FOREACH kind IN ARRAY ARRAY['run','version'] LOOP
            FOR subject IN EXECUTE format('SELECT to_jsonb(r) FROM public.%I r WHERE model_id=$1 '
                'AND project_branch_id=$2 ORDER BY id FOR UPDATE',
                CASE kind WHEN 'run' THEN 'model_runs' ELSE 'model_versions' END)
                USING model_source,branch
            LOOP
                SELECT * INTO receipt FROM lodge_private.model_snapshot_receipts
                    WHERE subject_kind=kind AND subject_id=(subject->>'id')::uuid FOR UPDATE;
                -- Missing historical evidence remains missing. Nothing is certified here.
                IF receipt.subject_id IS NULL THEN CONTINUE; END IF;
                before_digest:=CASE kind WHEN 'run' THEN lodge_private.model_run_digest(receipt.subject_id)
                    ELSE lodge_private.model_version_digest(receipt.subject_id) END;
                IF receipt.digest IS DISTINCT FROM before_digest OR receipt.project_id<>job.project_id
                  OR receipt.tenant_id IS DISTINCT FROM job.tenant_id OR receipt.branch_id IS DISTINCT FROM branch
                  OR receipt.actor_id IS DISTINCT FROM (CASE kind WHEN 'run' THEN subject->>'requested_by'
                       ELSE subject->>'created_by' END)::uuid THEN
                    RAISE EXCEPTION 'Original model history changed before merge' USING ERRCODE='42501'; END IF;
                INSERT INTO lodge_private.model_history_promotions(merge_run_id,subject_kind,subject_id,
                    project_id,branch_id,source_model_id,target_model_id,transaction_id,backend_pid,
                    original_receipt,original_row,expected_digest)
                VALUES(job.id,kind,receipt.subject_id,job.project_id,branch,model_source,model_target,
                    proof->>'transaction',pg_backend_pid(),to_jsonb(receipt),subject,
                    lodge_private.model_promoted_digest(kind,subject,model_target,source_model.task_type));
                count:=count+1;
            END LOOP;
        END LOOP;
        RETURN count;
    END IF;
    IF phase<>'finish' THEN RAISE EXCEPTION 'Invalid model merge phase' USING ERRCODE='42501'; END IF;
    FOR promotion IN SELECT * FROM lodge_private.model_history_promotions
        WHERE merge_run_id=job.id AND source_model_id=model_source AND target_model_id=model_target
          AND finished_at IS NULL ORDER BY subject_kind,subject_id FOR UPDATE
    LOOP
        SELECT * INTO receipt FROM lodge_private.model_snapshot_receipts
            WHERE subject_kind=promotion.subject_kind AND subject_id=promotion.subject_id FOR UPDATE;
        after_digest:=CASE promotion.subject_kind WHEN 'run'
            THEN lodge_private.model_run_digest(promotion.subject_id)
            ELSE lodge_private.model_version_digest(promotion.subject_id) END;
        IF promotion.transaction_id IS DISTINCT FROM proof->>'transaction'
          OR promotion.backend_pid<>pg_backend_pid() OR promotion.branch_id<>branch
          OR to_jsonb(receipt) IS DISTINCT FROM promotion.original_receipt
          OR after_digest IS DISTINCT FROM promotion.expected_digest THEN
            RAISE EXCEPTION 'Model merge changed original content or evidence' USING ERRCODE='42501'; END IF;
        SELECT coalesce(jsonb_agg(jsonb_set(source,'{asset_id}',to_jsonb(
            lodge_private.logical_access_target(job.project_id,source->>'asset_kind',
                (source->>'asset_id')::uuid)))),'[]') INTO refs
            FROM jsonb_array_elements(receipt.sources) source;
        UPDATE lodge_private.model_snapshot_receipts SET digest=after_digest,branch_id=NULL,sources=refs
            WHERE subject_kind=receipt.subject_kind AND subject_id=receipt.subject_id;
        UPDATE lodge_private.model_history_promotions SET finished_at=clock_timestamp()
            WHERE merge_run_id=promotion.merge_run_id AND subject_kind=promotion.subject_kind
              AND subject_id=promotion.subject_id;
        count:=count+1;
    END LOOP;
    RETURN count;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_promote_model_snapshot(text,text) FROM PUBLIC;
