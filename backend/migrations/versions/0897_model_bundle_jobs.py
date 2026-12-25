"""Persist cancellable model bundle jobs (registration, draft start, draft build)."""

from alembic import op
from sqlalchemy import text

from backend.core.db.tenant_policies import install_statements, tenant_tables

revision = "0897_model_bundle_jobs"
down_revision = "0896_access_reattest_links"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE model_bundle_jobs (
            id uuid PRIMARY KEY,
            tenant_id uuid,
            project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            project_branch_id uuid REFERENCES project_branches(id) ON DELETE CASCADE,
            model_id uuid NOT NULL REFERENCES model_assets(id) ON DELETE CASCADE,
            requested_by uuid NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
            operation varchar(32) NOT NULL
                CHECK (operation IN ('register_file','start_source','build_source')),
            request jsonb NOT NULL,
            status varchar(32) NOT NULL DEFAULT 'queued'
                CHECK (status IN ('queued','running','stalled','succeeded','failed','cancelled')),
            phase varchar(128) NOT NULL DEFAULT 'Waiting for a worker',
            result jsonb,
            error text,
            error_code varchar(64),
            error_status smallint,
            cancel_requested_at timestamptz,
            completed_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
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
            blocked_reason varchar(200)
        );
        CREATE INDEX ix_model_bundle_jobs_tenant_id ON model_bundle_jobs(tenant_id);
        CREATE INDEX ix_model_bundle_jobs_project_id ON model_bundle_jobs(project_id);
        CREATE INDEX ix_model_bundle_jobs_project_branch_id
            ON model_bundle_jobs(project_branch_id);
        CREATE INDEX ix_model_bundle_jobs_model_created
            ON model_bundle_jobs(model_id, created_at);
        CREATE INDEX ix_model_bundle_jobs_run_lease_active
            ON model_bundle_jobs(lease_expires_at)
            WHERE status IN ('queued','running','stalled');
        CREATE INDEX ix_model_bundle_jobs_run_dispatch_active
            ON model_bundle_jobs(dispatch_expires_at)
            WHERE status='queued';
    """)
    table = next(
        table for table in tenant_tables(op.get_bind()) if table.name == "model_bundle_jobs"
    )
    for statement in install_statements(table):
        op.execute(statement)
    op.execute("""
        CREATE POLICY lodge_model_bundle_job_owner ON model_bundle_jobs AS RESTRICTIVE
        USING (requested_by::text = nullif(current_setting('lodge.principal_id', true), ''))
        WITH CHECK (requested_by::text = nullif(current_setting('lodge.principal_id', true), ''))
    """)
    op.execute(
        "CREATE POLICY lodge_model_bundle_job_no_delete ON model_bundle_jobs "
        "AS RESTRICTIVE FOR DELETE USING (false)"
    )
    op.execute("""
        CREATE FUNCTION lodge_private.validate_model_bundle_job() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM public.model_assets m
                JOIN public.projects p ON p.id=m.project_id
                WHERE m.id=NEW.model_id AND m.project_id=NEW.project_id
                  AND m.tenant_id IS NOT DISTINCT FROM NEW.tenant_id
                  AND p.tenant_id IS NOT DISTINCT FROM NEW.tenant_id) THEN
                RAISE EXCEPTION 'model bundle job project or tenant mismatch'
                    USING ERRCODE='23514';
            END IF;
            IF TG_OP='INSERT' AND NOT lodge_private.history_caller_is_privileged() AND
                (NEW.status <> 'queued' OR NEW.lease_token IS NOT NULL OR NEW.result IS NOT NULL
                 OR NEW.cancel_requested_at IS NOT NULL OR NEW.error IS NOT NULL
                 OR NEW.error_code IS NOT NULL OR NEW.error_status IS NOT NULL) THEN
                RAISE EXCEPTION 'invalid initial model bundle job state' USING ERRCODE='42501';
            END IF;
            IF TG_OP='UPDATE' AND
                (NEW.id,NEW.tenant_id,NEW.project_id,NEW.project_branch_id,NEW.model_id,
                 NEW.requested_by,NEW.operation,NEW.request)
                IS DISTINCT FROM
                (OLD.id,OLD.tenant_id,OLD.project_id,OLD.project_branch_id,OLD.model_id,
                 OLD.requested_by,OLD.operation,OLD.request) THEN
                RAISE EXCEPTION 'model bundle job inputs are immutable' USING ERRCODE='23514';
            END IF;
            IF TG_OP='UPDATE' AND NOT lodge_private.history_caller_is_privileged() AND
                (to_jsonb(NEW) - ARRAY['cancel_requested_at','updated_at','status',
                                       'completed_at','phase'])
                IS DISTINCT FROM
                (to_jsonb(OLD) - ARRAY['cancel_requested_at','updated_at','status',
                                       'completed_at','phase']) THEN
                RAISE EXCEPTION 'only the worker can change model bundle job state'
                    USING ERRCODE='42501';
            END IF;
            IF TG_OP='UPDATE' AND NOT lodge_private.history_caller_is_privileged() AND (
                NEW.cancel_requested_at IS NULL OR
                (NEW.status,NEW.completed_at,NEW.phase) IS DISTINCT FROM
                (CASE WHEN OLD.status='queued' THEN 'cancelled' ELSE OLD.status END,
                 CASE WHEN OLD.status='queued' THEN NEW.completed_at ELSE OLD.completed_at END,
                 CASE WHEN OLD.status='queued' THEN 'Cancelled' ELSE OLD.phase END)
            ) THEN
                RAISE EXCEPTION 'only cancellation may change model bundle job state'
                    USING ERRCODE='42501';
            END IF;
            RETURN NEW;
        END
        $fn$;
        CREATE TRIGGER lodge_model_bundle_job_identity
        BEFORE INSERT OR UPDATE ON model_bundle_jobs
        FOR EACH ROW EXECUTE FUNCTION lodge_private.validate_model_bundle_job();
        REVOKE ALL ON FUNCTION lodge_private.validate_model_bundle_job() FROM PUBLIC;
    """)


def downgrade() -> None:
    if op.get_bind().scalar(text("SELECT EXISTS (SELECT 1 FROM model_bundle_jobs)")):
        raise RuntimeError("Model bundle job evidence must be retained")
    op.execute("DROP TABLE model_bundle_jobs")
    op.execute("DROP FUNCTION lodge_private.validate_model_bundle_job()")
