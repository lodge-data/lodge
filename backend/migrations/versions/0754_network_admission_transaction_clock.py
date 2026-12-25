"""Observe every policy statement without transaction-local mutable journal rows."""

from pathlib import Path

from alembic import op

from backend.migrations.concurrent_indexes import ensure_index_concurrently
from backend.migrations.lock_retry import execute_with_lock_retries

revision = "0754"
down_revision = "0753"
branch_labels = None
depends_on = None

_INDEX = "ix_network_analysis_changes_project_clock"
_CONSTRAINT = "network_analysis_changes_project_id_xact_id_key"
_SQL = Path(__file__).parents[1] / "sql"


def _transition(*, append: bool) -> None:
    trigger = (
        _SQL
        / (
            "0754_network_admission_transaction_clock.sql"
            if append
            else "0740_network_analysis_invalidation.sql"
        )
    ).read_text()
    trigger = trigger.split("REVOKE ALL ON FUNCTION", 1)[0]
    before, after = ("v1", "v2") if append else ("v2", "v1")
    constraint = (
        f"""
        IF EXISTS(SELECT 1 FROM pg_constraint WHERE conrelid=
            'lodge_private.network_analysis_changes'::regclass AND conname='{_CONSTRAINT}') THEN
            IF NOT EXISTS(SELECT 1 FROM pg_constraint WHERE conrelid=
                'lodge_private.network_analysis_changes'::regclass AND conname='{_CONSTRAINT}'
                AND pg_get_constraintdef(oid)='UNIQUE (project_id, xact_id)') THEN
                RAISE EXCEPTION 'Unexpected network analysis clock constraint';
            END IF;
            ALTER TABLE lodge_private.network_analysis_changes DROP CONSTRAINT {_CONSTRAINT};
        END IF;
    """
        if append
        else f"""
        -- Keep the latest event for every transaction before restoring uniqueness.
        DELETE FROM lodge_private.network_analysis_changes c USING (
            SELECT project_id,xact_id,max(id) keep FROM lodge_private.network_analysis_changes
            GROUP BY project_id,xact_id HAVING count(*)>1
        ) duplicates WHERE c.project_id=duplicates.project_id AND c.xact_id=duplicates.xact_id
            AND c.id<>duplicates.keep;
        IF NOT EXISTS(SELECT 1 FROM pg_constraint WHERE conrelid=
            'lodge_private.network_analysis_changes'::regclass AND conname='{_CONSTRAINT}') THEN
            ALTER TABLE lodge_private.network_analysis_changes ADD CONSTRAINT {_CONSTRAINT}
                UNIQUE(project_id,xact_id);
        END IF;
        DROP INDEX IF EXISTS lodge_private.{_INDEX};
    """
    )
    # One implicit transaction: cancellation restores constraint, functions and epoch.
    # A single short attempt never cancels readers or backups to acquire this lock.
    execute_with_lock_retries(
        op,
        [
            f"""
        SET LOCAL lock_timeout='250ms'; SET LOCAL statement_timeout='5s';
        DO $clock$
        DECLARE signature text; prefix text; definition text;
        BEGIN
            LOCK TABLE lodge_private.network_analysis_changes IN ACCESS EXCLUSIVE MODE;
            {constraint}
            EXECUTE $trigger${trigger}$trigger$;
            FOR signature,prefix IN SELECT * FROM (VALUES
                ('lodge_private.network_analysis_identity(uuid,text,text,text,boolean)',
                 'viewer-analysis'),
                ('public.lodge_network_binary_admission_identity(uuid)','shared-open-binary')
            ) functions(signature,prefix) LOOP
                definition:=pg_get_functiondef(signature::regprocedure);
                IF position(quote_literal(prefix||'-{before}') IN definition)>0 THEN
                    EXECUTE replace(definition,quote_literal(prefix||'-{before}'),
                        quote_literal(prefix||'-{after}'));
                ELSIF position(quote_literal(prefix||'-{after}') IN definition)=0 THEN
                    RAISE EXCEPTION 'Unexpected network analysis identity epoch';
                END IF;
            END LOOP;
        END $clock$;
    """
        ],
        attempts=1,
    )


def upgrade() -> None:
    ensure_index_concurrently(
        op,
        index_name=_INDEX,
        table_name="network_analysis_changes",
        columns=["project_id", "id"],
        schema="lodge_private",
        expected_fragments=("using btree (project_id, id)",),
        unexpected_fragments=("create unique index",),
    )
    _transition(append=True)


def downgrade() -> None:
    _transition(append=False)
