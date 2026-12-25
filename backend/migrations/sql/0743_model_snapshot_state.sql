-- No historical output is certified from its source's present classification.
CREATE TABLE IF NOT EXISTS lodge_private.model_snapshot_receipts (
    subject_kind text NOT NULL CHECK(subject_kind IN ('run','version')),
    subject_id uuid NOT NULL,
    project_id uuid NOT NULL,
    tenant_id uuid,
    branch_id uuid,
    actor_id uuid NOT NULL,
    digest text NOT NULL,
    sources jsonb NOT NULL DEFAULT '[]',
    input_runs uuid[] NOT NULL DEFAULT '{}',
    read_tuples uuid[],
    export_tuples uuid[],
    captured_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY(subject_kind,subject_id)
);
ALTER TABLE lodge_private.model_snapshot_receipts ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON lodge_private.model_snapshot_receipts FROM PUBLIC;

CREATE OR REPLACE FUNCTION lodge_private.model_run_digest(p_id uuid) RETURNS text
LANGUAGE sql STABLE SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT encode(public.digest(convert_to(jsonb_build_array(id,model_id,project_id,tenant_id,
        project_branch_id,requested_by,run_kind,input_bindings,run_spec,input_manifest_key,
        input_manifest_sha256,source_model_version_id,output_prefix,
        (SELECT m.task_type FROM public.model_assets m WHERE m.id=model_runs.model_id))::text,'UTF8'),'sha256'),'hex')
    FROM public.model_runs WHERE id=p_id
$fn$;
CREATE OR REPLACE FUNCTION lodge_private.model_version_digest(p_id uuid) RETURNS text
LANGUAGE sql STABLE SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT encode(public.digest(convert_to(jsonb_build_array(id,model_id,project_id,tenant_id,
        project_branch_id,created_by,runtime_kind,source_kind,training_run_id,artifact_key,artifact_sha256,
        artifact_size_bytes,manifest_key,manifest_sha256,environment_lock_key,
        environment_lock_sha256,input_schema,output_schema,metrics_summary,training_summary,
        (SELECT m.task_type FROM public.model_assets m WHERE m.id=model_versions.model_id))::text,
        'UTF8'),'sha256'),'hex') FROM public.model_versions WHERE id=p_id
$fn$;
CREATE OR REPLACE FUNCTION lodge_private.model_run_sources(p_id uuid) RETURNS jsonb
LANGUAGE sql STABLE SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT coalesce(jsonb_agg(DISTINCT ref),'[]'::jsonb) FROM (
        SELECT jsonb_build_object('asset_kind','model','asset_id',r.model_id) ref
        FROM public.model_runs r WHERE r.id=p_id
        UNION ALL
        SELECT jsonb_build_object('asset_kind',CASE WHEN b->>'kind'='video' THEN 'video' ELSE 'datatable' END,
            'asset_id',CASE WHEN b->>'kind'='video' THEN b->>'video_id' ELSE b->>'table_id' END)
        FROM public.model_runs r CROSS JOIN LATERAL jsonb_array_elements(r.input_bindings) b WHERE r.id=p_id
        UNION ALL
        SELECT jsonb_build_object('asset_kind','file','asset_id',b->>'file_id')
        FROM public.model_runs r CROSS JOIN LATERAL jsonb_array_elements(r.input_bindings) b
        WHERE r.id=p_id AND b->>'kind'='video'
    ) refs
$fn$;
REVOKE ALL ON FUNCTION lodge_private.model_run_digest(uuid),lodge_private.model_version_digest(uuid),
    lodge_private.model_run_sources(uuid) FROM PUBLIC;

-- A nested savepoint has its own xmin; test that it is still in this transaction.
CREATE OR REPLACE FUNCTION lodge_private.model_current_row(p_xmin xid) RETURNS boolean
LANGUAGE sql VOLATILE SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT pg_xact_status((pg_current_xact_id()::text::numeric
        - mod(pg_current_xact_id()::text::numeric,4294967296) + p_xmin::text::numeric
        - CASE WHEN p_xmin::text::numeric-mod(pg_current_xact_id()::text::numeric,4294967296)>2147483648
          THEN 4294967296 ELSE 0 END)::text::xid8)='in progress'
$fn$;
REVOKE ALL ON FUNCTION lodge_private.model_current_row(xid) FROM PUBLIC;
