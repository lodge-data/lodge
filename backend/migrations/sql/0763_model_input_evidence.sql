-- Row-derived requirements of one model input binding, computed once per
-- immutable original snapshot and current head. Readers still check every
-- requirement against their own scope; only the scan of stored rows is reused.
CREATE TABLE IF NOT EXISTS lodge_private.model_input_evidence (
    digest text PRIMARY KEY CHECK(digest ~ '^[0-9a-f]{64}$'),
    tenant_id uuid,
    project_id uuid NOT NULL,
    source_table_id uuid NOT NULL,
    source_transaction_id uuid NOT NULL,
    current_table_id uuid NOT NULL,
    current_transaction_id uuid NOT NULL,
    matched boolean NOT NULL,
    original_reads uuid[] NOT NULL,
    original_exports uuid[] NOT NULL,
    matched_reads uuid[] NOT NULL,
    matched_exports uuid[] NOT NULL,
    computed_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX IF NOT EXISTS model_input_evidence_heads
    ON lodge_private.model_input_evidence(source_transaction_id,current_table_id,current_transaction_id);
ALTER TABLE lodge_private.model_input_evidence ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON lodge_private.model_input_evidence FROM PUBLIC;

-- One warm-up attempt per run and set of current input heads, so a run whose
-- evidence cannot be computed (an inactive requester, a denied input) is not
-- retried on every tick until one of its inputs changes again.
CREATE TABLE IF NOT EXISTS lodge_private.model_input_evidence_attempts (
    run_id uuid PRIMARY KEY,
    heads text NOT NULL,
    attempted_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
ALTER TABLE lodge_private.model_input_evidence_attempts ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON lodge_private.model_input_evidence_attempts FROM PUBLIC;

CREATE OR REPLACE FUNCTION lodge_private.model_run_input_heads(p_run uuid) RETURNS text
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT coalesce(string_agg(b->>'table_id' || ':' || coalesce(t.live_transaction_id::text,''),
                               ',' ORDER BY b->>'table_id'), '')
    FROM public.model_runs r
    CROSS JOIN LATERAL jsonb_array_elements(r.input_bindings::jsonb) b
    LEFT JOIN public.data_tables t ON t.id=(b->>'table_id')::uuid
    WHERE r.id=p_run AND coalesce(b->>'kind','datatable')='datatable'
$fn$;
REVOKE ALL ON FUNCTION lodge_private.model_run_input_heads(uuid) FROM PUBLIC;

CREATE OR REPLACE FUNCTION lodge_model_input_evidence(p_payload text,p_signature text,p_data text)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE proof jsonb; command text; tenant uuid; project uuid; data jsonb; found_row
    lodge_private.model_input_evidence%ROWTYPE; result jsonb;
BEGIN
    proof:=lodge_private.verify_auth_assertion(p_payload,p_signature,'lodge-db:model-input-evidence');
    IF proof-ARRAY['v','aud','iat','exp','nonce','command','actor','tenant','project','digest',
        'source_table','source_transaction','current_table','current_transaction','limit','run',
        'transaction','backend','data_sha256']<>'{}'::jsonb
      OR proof->>'transaction' IS DISTINCT FROM pg_current_xact_id()::text
      OR (proof->>'backend')::integer IS DISTINCT FROM pg_backend_pid()
      OR (p_data IS NOT NULL AND encode(public.digest(convert_to(p_data,'UTF8'),'sha256'),'hex')
          IS DISTINCT FROM proof->>'data_sha256') THEN
        RAISE EXCEPTION 'Invalid model input evidence command' USING ERRCODE='42501';
    END IF;
    command:=proof->>'command';
    IF command='stale' THEN
        -- Reviewed system worker only: the caller names no principal or tenant.
        IF nullif(current_setting('lodge.principal_kind',true),'') IS NOT NULL
          OR proof->>'actor' IS NOT NULL THEN
            RAISE EXCEPTION 'A reviewed worker is required' USING ERRCODE='42501';
        END IF;
        SELECT coalesce(jsonb_agg(jsonb_build_object(
                'run',s.id,'tenant',s.tenant_id,'project',s.project_id,
                'branch',s.project_branch_id,'actor',s.requested_by)),'[]'::jsonb)
        INTO result FROM (
            SELECT r.id,r.tenant_id,r.project_id,r.project_branch_id,r.requested_by
            FROM public.model_runs r
            JOIN lodge_private.model_snapshot_receipts c
                ON c.subject_kind='run' AND c.subject_id=r.id AND c.captured_at IS NOT NULL
            WHERE r.status IN ('succeeded','failed','cancelled')
              AND EXISTS(
                SELECT 1 FROM jsonb_array_elements(r.input_bindings::jsonb) b
                JOIN public.data_tables t ON t.id=(b->>'table_id')::uuid
                WHERE coalesce(b->>'kind','datatable')='datatable'
                  AND t.live_transaction_id IS DISTINCT FROM (b->>'transaction_id')::uuid
                  AND NOT EXISTS(SELECT 1 FROM lodge_private.model_input_evidence e
                      WHERE e.source_transaction_id=(b->>'transaction_id')::uuid
                        AND e.current_table_id=t.id
                        AND e.current_transaction_id=t.live_transaction_id))
              AND NOT EXISTS(SELECT 1 FROM lodge_private.model_input_evidence_attempts a
                  WHERE a.run_id=r.id AND a.heads=lodge_private.model_run_input_heads(r.id))
            ORDER BY r.created_at DESC
            LIMIT least(greatest(coalesce((proof->>'limit')::integer,0),0),500)
        ) s;
        RETURN result;
    END IF;
    tenant:=nullif(proof->>'tenant','')::uuid;
    IF current_setting('lodge.principal_kind',true) IS DISTINCT FROM 'user'
      OR current_setting('lodge.principal_id',true) IS DISTINCT FROM proof->>'actor'
      OR nullif(current_setting('lodge.tenant_id',true),'')::uuid IS DISTINCT FROM tenant THEN
        RAISE EXCEPTION 'Current model reader is required' USING ERRCODE='42501';
    END IF;
    IF command='attempt' THEN
        IF NOT EXISTS(SELECT 1 FROM public.model_runs r WHERE r.id=(proof->>'run')::uuid
            AND r.tenant_id IS NOT DISTINCT FROM tenant) THEN
            RAISE EXCEPTION 'Model run is unavailable' USING ERRCODE='42501';
        END IF;
        INSERT INTO lodge_private.model_input_evidence_attempts(run_id,heads)
        VALUES((proof->>'run')::uuid,lodge_private.model_run_input_heads((proof->>'run')::uuid))
        ON CONFLICT(run_id) DO UPDATE SET heads=excluded.heads,attempted_at=clock_timestamp();
        RETURN NULL;
    END IF;
    project:=(proof->>'project')::uuid;
    IF (proof->>'digest') !~ '^[0-9a-f]{64}$'
      OR NOT EXISTS(SELECT 1 FROM public.data_tables t WHERE t.id=(proof->>'source_table')::uuid
          AND t.project_id=project AND t.tenant_id IS NOT DISTINCT FROM tenant)
      OR NOT EXISTS(SELECT 1 FROM public.data_table_transactions x
          WHERE x.id=(proof->>'source_transaction')::uuid
            AND x.datatable_id=(proof->>'source_table')::uuid)
      OR NOT EXISTS(SELECT 1 FROM public.data_tables t WHERE t.id=(proof->>'current_table')::uuid
          AND t.project_id=project AND t.tenant_id IS NOT DISTINCT FROM tenant
          AND t.live_transaction_id=(proof->>'current_transaction')::uuid) THEN
        RAISE EXCEPTION 'Model input evidence does not match its tables' USING ERRCODE='42501';
    END IF;
    IF command='get' THEN
        SELECT * INTO found_row FROM lodge_private.model_input_evidence e
            WHERE e.digest=proof->>'digest' AND e.project_id=project
              AND e.tenant_id IS NOT DISTINCT FROM tenant;
        IF found_row.digest IS NULL THEN RETURN NULL; END IF;
        RETURN jsonb_build_object('matched',found_row.matched,
            'original_reads',to_jsonb(found_row.original_reads),
            'original_exports',to_jsonb(found_row.original_exports),
            'matched_reads',to_jsonb(found_row.matched_reads),
            'matched_exports',to_jsonb(found_row.matched_exports));
    ELSIF command='put' THEN
        IF p_data IS NULL THEN
            RAISE EXCEPTION 'Model input evidence is required' USING ERRCODE='42501';
        END IF;
        data:=p_data::jsonb;
        INSERT INTO lodge_private.model_input_evidence(digest,tenant_id,project_id,
            source_table_id,source_transaction_id,current_table_id,current_transaction_id,
            matched,original_reads,original_exports,matched_reads,matched_exports)
        VALUES(proof->>'digest',tenant,project,(proof->>'source_table')::uuid,
            (proof->>'source_transaction')::uuid,(proof->>'current_table')::uuid,
            (proof->>'current_transaction')::uuid,(data->>'matched')::boolean,
            ARRAY(SELECT jsonb_array_elements_text(data->'original_reads')::uuid),
            ARRAY(SELECT jsonb_array_elements_text(data->'original_exports')::uuid),
            ARRAY(SELECT jsonb_array_elements_text(data->'matched_reads')::uuid),
            ARRAY(SELECT jsonb_array_elements_text(data->'matched_exports')::uuid))
        ON CONFLICT(digest) DO NOTHING;
        RETURN NULL;
    END IF;
    RAISE EXCEPTION 'Invalid model input evidence command' USING ERRCODE='42501';
END
$fn$;
