"""Review retained model sources against their original project scope and hashes."""

import logging

from alembic import op

from backend.migrations.history_scope_review import review_original_model_scopes
from backend.migrations.model_history_recovery import run_recovery

revision = "0760"
down_revision = "0759"
branch_labels = None
depends_on = None
logger = logging.getLogger(__name__)


def upgrade() -> None:
    op.execute("""
        ALTER TABLE lodge_private.model_history_recovery ADD COLUMN scope_review jsonb;
        DO $patch$ DECLARE definition text; BEGIN
            definition:=pg_get_functiondef('public.lodge_model_history_review_floor(uuid)'::regprocedure);
            IF position('h.unrestricted_at_migration' IN definition)=0 THEN
                RAISE EXCEPTION 'Canonical model history review admission changed';
            END IF;
            definition:=replace(definition,'h.unrestricted_at_migration',
                '(h.unrestricted_at_migration OR '
                'coalesce((h.scope_review->>''project_scope_verified'')::boolean,false))');
            EXECUTE definition;
        END $patch$;
    """)
    with op.get_context().autocommit_block():
        review_original_model_scopes()
        result = run_recovery(report=logger.info)
        logger.info("Retained model history review complete: %s", result)


def downgrade() -> None:
    raise RuntimeError("Original model review evidence must be retained")
