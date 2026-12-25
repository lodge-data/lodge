"""Review retained model sources before enforcing new model snapshot receipts."""

import logging

from alembic import op

from backend.migrations.model_history_recovery import command_definition, run_recovery

revision = "0758"
down_revision = "0757"
branch_labels = None
depends_on = None
logger = logging.getLogger(__name__)


def upgrade() -> None:
    op.execute("""
        ALTER TABLE lodge_private.model_snapshot_receipts
            ADD COLUMN IF NOT EXISTS reviewed_runs uuid[] NOT NULL DEFAULT '{}';
        CREATE TABLE IF NOT EXISTS lodge_private.model_history_recovery (
            subject_kind text NOT NULL CHECK(subject_kind IN ('run','version')),
            subject_id uuid NOT NULL,
            project_id uuid NOT NULL REFERENCES public.projects(id) ON DELETE CASCADE,
            original_digest text NOT NULL,
            original_created_at timestamptz NOT NULL,
            original_record jsonb NOT NULL,
            unrestricted_at_migration boolean NOT NULL DEFAULT false,
            outcome text NOT NULL DEFAULT 'pending'
                CHECK(outcome IN ('pending','recovered','unavailable')),
            failure text,
            reviewed_at timestamptz,
            recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            PRIMARY KEY(subject_kind,subject_id)
        );
        ALTER TABLE lodge_private.model_history_recovery ENABLE ROW LEVEL SECURITY;
        REVOKE ALL ON lodge_private.model_history_recovery FROM PUBLIC;
        INSERT INTO lodge_private.model_history_recovery
            (subject_kind,subject_id,project_id,original_digest,original_created_at,
             original_record,unrestricted_at_migration)
        SELECT 'run',r.id,r.project_id,lodge_private.model_run_digest(r.id),
            r.created_at,to_jsonb(r),
            NOT EXISTS(SELECT 1 FROM public.access_tuples t WHERE t.project_id=r.project_id)
            AND NOT EXISTS(SELECT 1 FROM lodge_private.legacy_access_sources s
                WHERE s.project_id=r.project_id)
            AND NOT EXISTS(SELECT 1 FROM lodge_private.legacy_marking_keys k
                WHERE k.project_id=r.project_id)
        FROM public.model_runs r WHERE r.status IN ('succeeded','failed','cancelled')
            AND NOT EXISTS(SELECT 1 FROM lodge_private.model_snapshot_receipts s
                WHERE s.subject_kind='run' AND s.subject_id=r.id)
        UNION ALL
        SELECT 'version',v.id,v.project_id,lodge_private.model_version_digest(v.id),
            v.created_at,to_jsonb(v),
            NOT EXISTS(SELECT 1 FROM public.access_tuples t WHERE t.project_id=v.project_id)
            AND NOT EXISTS(SELECT 1 FROM lodge_private.legacy_access_sources s
                WHERE s.project_id=v.project_id)
            AND NOT EXISTS(SELECT 1 FROM lodge_private.legacy_marking_keys k
                WHERE k.project_id=v.project_id)
        FROM public.model_versions v WHERE NOT EXISTS(
            SELECT 1 FROM lodge_private.model_snapshot_receipts s
                WHERE s.subject_kind='version' AND s.subject_id=v.id)
        ON CONFLICT DO NOTHING;
    """)
    op.execute("""
        CREATE FUNCTION public.lodge_model_history_review_floor(p_run uuid) RETURNS uuid[]
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path=pg_catalog,public,pg_temp AS $fn$
            SELECT ARRAY(SELECT t.id FROM public.access_tuples t
                         WHERE t.project_id=r.project_id)
            FROM public.model_runs r JOIN lodge_private.model_history_recovery h
                ON h.subject_kind='run' AND h.subject_id=r.id
            WHERE r.id=p_run AND h.unrestricted_at_migration
                AND h.original_digest=lodge_private.model_run_digest(r.id)
                AND r.tenant_id IS NOT DISTINCT FROM
                    nullif(current_setting('lodge.tenant_id',true),'')::uuid
                AND lodge_private.transfer_principal_current(r.project_id)
                AND NOT EXISTS(SELECT 1 FROM public.access_tuples t
                    WHERE t.project_id=r.project_id AND NOT EXISTS(
                        SELECT 1 FROM public.principal_visible_tuples v
                        WHERE v.project_id=t.project_id AND v.tuple_id=t.id
                            AND v.principal_kind=current_setting('lodge.principal_kind',true)
                            AND v.principal_id=current_setting('lodge.principal_id',true)))
        $fn$;
        REVOKE ALL ON FUNCTION public.lodge_model_history_review_floor(uuid) FROM PUBLIC;
        DO $grants$ BEGIN
            IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='lodge_app') THEN
                GRANT EXECUTE ON FUNCTION public.lodge_model_history_review_floor(uuid)
                    TO lodge_app;
            END IF;
        END $grants$;
    """)
    op.execute(command_definition())
    # The baseline must commit before independent governed reader transactions
    # can review it. Each result is then durable and resumable independently.
    with op.get_context().autocommit_block():
        result = run_recovery(report=logger.info)
        logger.info("Retained model history review complete: %s", result)


def downgrade() -> None:
    raise RuntimeError("Retained model source reviews and their audit evidence must be preserved")
