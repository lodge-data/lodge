"""Restore deferred file conversion's persisted uploader through the normal worker pool."""

from alembic import op

revision = "0753"
down_revision = "0752a"
branch_labels = None
depends_on = None

_ANCHOR = "WHEN 'submit_model_run' THEN"
_CLAUSE = """WHEN 'promote_saved_file' THEN
            SELECT j.started_by, j.tenant_id INTO owner_id, owning_tenant
            FROM public.ingestion_jobs j WHERE j.id = p_job AND j.job_type = 'file_promotion';
        """


def _definition() -> str:
    return (
        op.get_bind()
        .exec_driver_sql(
            "SELECT pg_get_functiondef('public.lodge_worker_principal(text,uuid)'::regprocedure)"
        )
        .scalar_one()
    )


def upgrade() -> None:
    definition = _definition()
    if _ANCHOR not in definition or "WHEN 'promote_saved_file' THEN" in definition:
        raise RuntimeError("Worker principal recovery inventory changed")
    op.execute(definition.replace(_ANCHOR, _CLAUSE + _ANCHOR, 1))


def downgrade() -> None:
    definition = _definition()
    if _CLAUSE not in definition:
        raise RuntimeError("File promotion principal recovery inventory changed")
    op.execute(definition.replace(_CLAUSE, "", 1))
