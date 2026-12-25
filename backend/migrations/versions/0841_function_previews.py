"""Persist cancellable function preview runs."""

from alembic import op
from sqlalchemy import text

from backend.core.db.tenant_policies import install_statements, tenant_tables

revision = "0841_function_previews"
down_revision = "0840_cross_project_links"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE function_preview_runs (
            id uuid PRIMARY KEY,
            tenant_id uuid,
            project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            project_branch_id uuid REFERENCES project_branches(id) ON DELETE CASCADE,
            function_id uuid NOT NULL REFERENCES functions(id) ON DELETE RESTRICT,
            requested_by uuid NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
            status varchar(32) NOT NULL DEFAULT 'queued'
                CHECK (status IN ('queued','running','stalled','succeeded','failed','cancelled')),
            phase varchar(128) NOT NULL DEFAULT 'Waiting for a worker',
            source_code text NOT NULL,
            function_snapshot jsonb NOT NULL,
            settings jsonb NOT NULL,
            inputs jsonb NOT NULL,
            result jsonb,
            error text,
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
        CREATE INDEX ix_function_preview_runs_tenant_id ON function_preview_runs(tenant_id);
        CREATE INDEX ix_function_preview_runs_project_id ON function_preview_runs(project_id);
        CREATE INDEX ix_function_preview_runs_project_branch_id
            ON function_preview_runs(project_branch_id);
        CREATE INDEX ix_function_preview_runs_function_id ON function_preview_runs(function_id);
        CREATE INDEX ix_function_preview_project ON function_preview_runs(project_id,created_at);
        CREATE INDEX ix_function_preview_runs_run_lease_active
            ON function_preview_runs(lease_expires_at)
            WHERE status IN ('queued','running','stalled');
        CREATE INDEX ix_function_preview_runs_run_dispatch_active
            ON function_preview_runs(dispatch_expires_at)
            WHERE status='queued';
    """)
    table = next(
        table for table in tenant_tables(op.get_bind()) if table.name == "function_preview_runs"
    )
    for statement in install_statements(table):
        op.execute(statement)
    op.execute("""
        CREATE POLICY lodge_function_preview_owner ON function_preview_runs AS RESTRICTIVE
        USING (requested_by::text = nullif(current_setting('lodge.principal_id', true), ''))
        WITH CHECK (requested_by::text = nullif(current_setting('lodge.principal_id', true), ''))
    """)
    op.execute(
        "CREATE POLICY lodge_function_preview_no_delete ON function_preview_runs "
        "AS RESTRICTIVE FOR DELETE USING (false)"
    )
    op.execute("""
        CREATE FUNCTION lodge_private.validate_function_preview() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM public.functions f
                JOIN public.projects p ON p.id=f.project_id
                WHERE f.id=NEW.function_id AND f.project_id=NEW.project_id
                  AND f.tenant_id IS NOT DISTINCT FROM NEW.tenant_id
                  AND p.tenant_id IS NOT DISTINCT FROM NEW.tenant_id) THEN
                RAISE EXCEPTION 'function preview project or tenant mismatch' USING ERRCODE='23514';
            END IF;
            IF TG_OP='INSERT' AND NOT lodge_private.history_caller_is_privileged() AND
                (NEW.status <> 'queued' OR NEW.lease_token IS NOT NULL OR NEW.result IS NOT NULL
                 OR NEW.cancel_requested_at IS NOT NULL OR NEW.error IS NOT NULL) THEN
                RAISE EXCEPTION 'invalid initial function preview state' USING ERRCODE='42501';
            END IF;
            IF TG_OP='UPDATE' AND
                (NEW.id,NEW.tenant_id,NEW.project_id,NEW.project_branch_id,NEW.function_id,
                 NEW.requested_by,NEW.source_code,NEW.function_snapshot,NEW.settings,NEW.inputs)
                IS DISTINCT FROM
                (OLD.id,OLD.tenant_id,OLD.project_id,OLD.project_branch_id,OLD.function_id,
                 OLD.requested_by,OLD.source_code,OLD.function_snapshot,OLD.settings,OLD.inputs)
                 THEN
                RAISE EXCEPTION 'function preview inputs are immutable' USING ERRCODE='23514';
            END IF;
            IF TG_OP='UPDATE' AND NOT lodge_private.history_caller_is_privileged() AND
                (to_jsonb(NEW) - ARRAY['cancel_requested_at','updated_at','status',
                                       'completed_at','phase'])
                IS DISTINCT FROM
                (to_jsonb(OLD) - ARRAY['cancel_requested_at','updated_at','status',
                                       'completed_at','phase']) THEN
                RAISE EXCEPTION 'only the worker can change preview state' USING ERRCODE='42501';
            END IF;
            IF TG_OP='UPDATE' AND NOT lodge_private.history_caller_is_privileged() AND (
                NEW.cancel_requested_at IS NULL OR
                (NEW.status,NEW.completed_at,NEW.phase) IS DISTINCT FROM
                (CASE WHEN OLD.status='queued' THEN 'cancelled' ELSE OLD.status END,
                 CASE WHEN OLD.status='queued' THEN NEW.completed_at ELSE OLD.completed_at END,
                 CASE WHEN OLD.status='queued' THEN 'Cancelled' ELSE OLD.phase END)
            ) THEN
                RAISE EXCEPTION 'only cancellation may change preview state' USING ERRCODE='42501';
            END IF;
            RETURN NEW;
        END
        $fn$;
        CREATE TRIGGER lodge_function_preview_identity
        BEFORE INSERT OR UPDATE ON function_preview_runs
        FOR EACH ROW EXECUTE FUNCTION lodge_private.validate_function_preview();
        REVOKE ALL ON FUNCTION lodge_private.validate_function_preview() FROM PUBLIC;
    """)


def downgrade() -> None:
    if op.get_bind().scalar(text("SELECT EXISTS (SELECT 1 FROM function_preview_runs)")):
        raise RuntimeError("Function preview evidence must be retained")
    op.execute("DROP TABLE function_preview_runs")
    op.execute("DROP FUNCTION lodge_private.validate_function_preview()")
