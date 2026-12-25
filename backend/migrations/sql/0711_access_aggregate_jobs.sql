CREATE TABLE access_aggregate_jobs (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id uuid,
    project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    rule_id uuid NOT NULL,
    version integer NOT NULL,
    kind varchar(16) NOT NULL CHECK (kind IN ('approve','release')),
    requested_by uuid NOT NULL,
    status varchar(16) NOT NULL DEFAULT 'queued'
        CHECK (status IN ('queued','running','stalled','succeeded','failed','cancelled')),
    phase varchar(128) NOT NULL DEFAULT 'Waiting for a worker',
    progress integer NOT NULL DEFAULT 0 CHECK (progress BETWEEN 0 AND 100),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    cancel_requested_at timestamptz,
    completed_at timestamptz,
    error_text text,
    lease_token uuid,
    lease_expires_at timestamptz,
    heartbeat_at timestamptz,
    progress_at timestamptz,
    deadline_at timestamptz,
    first_claimed_at timestamptz,
    last_dispatched_at timestamptz,
    dispatch_expires_at timestamptz,
    dispatch_count integer NOT NULL DEFAULT 0,
    attempt_count integer NOT NULL DEFAULT 0,
    work_units_done bigint NOT NULL DEFAULT 0,
    work_units_total bigint,
    failure_kind varchar(32),
    blocked_reason varchar(200),
    FOREIGN KEY (rule_id,version) REFERENCES access_aggregate_rule_versions(rule_id,version),
    FOREIGN KEY (rule_id,project_id) REFERENCES access_aggregate_rules(id,project_id),
    CHECK (status <> 'queued' OR lease_token IS NULL)
);
CREATE UNIQUE INDEX uq_access_aggregate_jobs_active ON access_aggregate_jobs(rule_id)
    WHERE status IN ('queued','running','stalled');
CREATE INDEX ix_access_aggregate_jobs_run_lease_active ON access_aggregate_jobs(lease_expires_at)
    WHERE status IN ('queued','running','stalled');
CREATE INDEX ix_access_aggregate_jobs_run_dispatch_active ON access_aggregate_jobs(dispatch_expires_at)
    WHERE status='queued';
CREATE INDEX ix_access_aggregate_jobs_project_id ON access_aggregate_jobs(project_id);
CREATE INDEX ix_access_aggregate_jobs_rule_id ON access_aggregate_jobs(rule_id);
CREATE INDEX ix_access_aggregate_jobs_tenant_id ON access_aggregate_jobs(tenant_id);

-- Population membership, source manifests and intermediate values are never
-- readable through an admin status endpoint or ordinary runtime connection.
CREATE TABLE lodge_private.access_aggregate_job_evidence (
    job_id uuid PRIMARY KEY REFERENCES public.access_aggregate_jobs(id) ON DELETE CASCADE,
    source_manifest jsonb NOT NULL,
    source_evidence jsonb NOT NULL,
    collected_at timestamptz NOT NULL DEFAULT now()
);
REVOKE ALL ON lodge_private.access_aggregate_job_evidence FROM PUBLIC;

CREATE FUNCTION lodge_private.validate_aggregate_job() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
BEGIN
    IF TG_OP='UPDATE' AND NOT lodge_private.history_caller_is_privileged() AND
        (to_jsonb(NEW) - ARRAY['cancel_requested_at','updated_at','status','completed_at','phase'])
        IS DISTINCT FROM
        (to_jsonb(OLD) - ARRAY['cancel_requested_at','updated_at','status','completed_at','phase']) THEN
        RAISE EXCEPTION 'only the worker can change benchmark execution state' USING ERRCODE='42501';
    END IF;
    IF TG_OP='UPDATE' AND NOT lodge_private.history_caller_is_privileged() AND (
        NEW.cancel_requested_at IS NULL OR
        (NEW.status,NEW.completed_at,NEW.phase) IS DISTINCT FROM
        (CASE WHEN OLD.status='queued' THEN 'cancelled' ELSE OLD.status END,
         CASE WHEN OLD.status='queued' THEN NEW.completed_at ELSE OLD.completed_at END,
         CASE WHEN OLD.status='queued' THEN 'Cancelled' ELSE OLD.phase END)
    ) THEN
        RAISE EXCEPTION 'only cancellation may change benchmark execution state' USING ERRCODE='42501';
    END IF;
    IF TG_OP='UPDATE' AND
       (NEW.project_id,NEW.rule_id,NEW.version,NEW.kind,NEW.requested_by,NEW.tenant_id)
       IS DISTINCT FROM
       (OLD.project_id,OLD.rule_id,OLD.version,OLD.kind,OLD.requested_by,OLD.tenant_id) THEN
        RAISE EXCEPTION 'benchmark job identity is immutable' USING ERRCODE='23514';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM public.projects p WHERE p.id=NEW.project_id
        AND p.tenant_id IS NOT DISTINCT FROM NEW.tenant_id) THEN
        RAISE EXCEPTION 'benchmark job tenant does not match project' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END
$fn$;
CREATE TRIGGER lodge_aggregate_job_identity BEFORE INSERT OR UPDATE ON access_aggregate_jobs
FOR EACH ROW EXECUTE FUNCTION lodge_private.validate_aggregate_job();
REVOKE ALL ON FUNCTION lodge_private.validate_aggregate_job() FROM PUBLIC;
