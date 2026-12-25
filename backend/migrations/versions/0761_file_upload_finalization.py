"""Fenced, recoverable upload finalization in the existing upload-session namespace."""

from pathlib import Path

from alembic import op

from backend.core.db.tenant_policies import install_statements, tenant_tables

revision = "0761"
down_revision = "0760"
branch_labels = None
depends_on = None
_ANCHOR = "WHEN 'submit_model_run' THEN"
_CLAUSE = """WHEN 'finalize_file_upload' THEN
            SELECT s.created_by, s.tenant_id INTO owner_id, owning_tenant
            FROM public.file_upload_sessions s WHERE s.id = p_job;
        """


def _definition():
    return (
        op.get_bind()
        .exec_driver_sql(
            "SELECT pg_get_functiondef('public.lodge_worker_principal(text,uuid)'::regprocedure)"
        )
        .scalar_one()
    )


def _install_upload_policies():
    table = next(
        table for table in tenant_tables(op.get_bind()) if table.name == "file_upload_sessions"
    )
    for statement in install_statements(table):
        op.execute(statement)


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '1s'")
    op.execute("SET LOCAL statement_timeout = '10s'")
    op.execute((Path(__file__).parents[1] / "sql/0761_file_upload_finalization.sql").read_text())
    _install_upload_policies()
    definition = _definition()
    if _ANCHOR not in definition or "WHEN 'finalize_file_upload' THEN" in definition:
        raise RuntimeError("Upload principal recovery inventory changed")
    op.execute(definition.replace(_ANCHOR, _CLAUSE + _ANCHOR, 1))


def downgrade() -> None:
    op.execute("""DO $$ BEGIN
      IF EXISTS (SELECT 1 FROM file_upload_sessions
                 WHERE status IN ('finalizing','checking','stalled','failed')) THEN
        RAISE EXCEPTION 'Finish or cancel active and failed file uploads before downgrading';
      END IF;
    END $$""")
    definition = _definition()
    if _CLAUSE not in definition:
        raise RuntimeError("Upload principal recovery inventory changed")
    op.execute(definition.replace(_CLAUSE, "", 1))
    op.execute("DROP INDEX ix_file_upload_sessions_run_lease_active")
    op.execute("DROP INDEX ix_file_upload_sessions_run_dispatch_active")
    op.execute("ALTER TABLE file_upload_sessions DROP CONSTRAINT ck_file_upload_sessions_status")
    op.execute(
        "ALTER TABLE file_upload_sessions ADD CONSTRAINT ck_file_upload_sessions_status "
        "CHECK (status IN ('open','completed','aborted'))"
    )
    op.execute("ALTER TABLE file_upload_sessions DROP COLUMN lease_token")
    op.execute("ALTER TABLE file_upload_sessions DROP COLUMN lease_expires_at")
    op.execute("ALTER TABLE file_upload_sessions DROP COLUMN heartbeat_at")
    op.execute("ALTER TABLE file_upload_sessions DROP COLUMN progress_at")
    op.execute("ALTER TABLE file_upload_sessions DROP COLUMN deadline_at")
    op.execute("ALTER TABLE file_upload_sessions DROP COLUMN first_claimed_at")
    op.execute("ALTER TABLE file_upload_sessions DROP COLUMN last_dispatched_at")
    op.execute("ALTER TABLE file_upload_sessions DROP COLUMN dispatch_expires_at")
    op.execute("ALTER TABLE file_upload_sessions DROP COLUMN dispatch_count")
    op.execute("ALTER TABLE file_upload_sessions DROP COLUMN attempt_count")
    op.execute("ALTER TABLE file_upload_sessions DROP COLUMN work_units_done")
    op.execute("ALTER TABLE file_upload_sessions DROP COLUMN work_units_total")
    op.execute("ALTER TABLE file_upload_sessions DROP COLUMN failure_kind")
    op.execute("ALTER TABLE file_upload_sessions DROP COLUMN blocked_reason")
    op.execute("ALTER TABLE file_upload_sessions DROP COLUMN phase")
    op.execute("ALTER TABLE file_upload_sessions DROP COLUMN finalization_context")
    op.execute("ALTER TABLE file_upload_sessions DROP COLUMN error_message")
    op.execute("ALTER TABLE file_upload_sessions DROP COLUMN completed_at")
    op.execute("ALTER TABLE file_upload_sessions DROP COLUMN cancel_requested_at")
    _install_upload_policies()
