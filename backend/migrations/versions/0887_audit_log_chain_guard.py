"""Refuse audit_log writes that would break its hash chain.

Each ``audit_log`` row hashes the row before it, across tenants, so deleting or
changing any row makes every later verification fail. The application keeps
hash-chained tables out of tenant purges and project tenant moves, but that
protection holds only while every future table walker remembers the
``HASH_CHAINED_TABLES`` registry. This trigger is the database backstop.

Refused, unless the transaction set ``lodge.audit_chain_repair`` to ``on``:

- DELETE of any row, and TRUNCATE of the table.
- UPDATE that changes any column other than ``updated_at``. The row hash
  covers every column except ``updated_at`` (``canonicalize_row``), plus
  ``prev_hash`` and ``row_hash`` themselves. Comparing the whole row minus
  ``updated_at`` also refuses columns added later until someone decides on
  purpose that they are outside the hash.

INSERT is untouched, so the hot append path pays nothing.

The only sanctioned writer is ``repair_known_mutations``, which sets the flag
with ``set_config(..., true)`` inside its chain-locked transaction, so the
permission ends with that transaction.

The schema owner does not bypass the guard. Migrations and the repair script
run as the owner, and an owner exemption would let any migration rewrite the
chain without saying so. The owner can still drop the trigger, but that is a
deliberate, reviewable act, and the chain verifier detects any rewrite made
after it. The flag guards against accidents, not against an attacker with SQL
access: any role may set it, and detection of deliberate tampering remains the
hash chain's job.

``CREATE TRIGGER`` takes SHARE ROW EXCLUSIVE on ``audit_log``, which waits for
open transactions that appended audit rows. The migration engine's 250 ms
``lock_timeout`` (``backend/core/db/migration_timeouts.py``) makes a blocked
attempt fail and the deploy loop retry, instead of queueing every request that
appends an audit row behind the DDL.

Revision ID: 0887_audit_log_chain_guard
Revises: 0886_project_dimension_ids
"""

from alembic import op

revision = "0887_audit_log_chain_guard"
down_revision = "0886_project_dimension_ids"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE FUNCTION public.lodge_audit_log_chain_guard()
        RETURNS trigger LANGUAGE plpgsql
        SET search_path = pg_catalog, public, pg_temp AS $fn$
        BEGIN
            IF current_setting('lodge.audit_chain_repair', true) = 'on'
               OR (TG_OP = 'UPDATE'
                   AND (to_jsonb(NEW) - 'updated_at') = (to_jsonb(OLD) - 'updated_at')) THEN
                -- OLD lets a DELETE proceed; NEW is NULL for TRUNCATE, where it is ignored.
                RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
            END IF;
            RAISE EXCEPTION 'audit_log is append-only: % would break the audit hash chain',
                TG_OP
                USING HINT = 'Only the audit chain repair may rewrite audit_log rows; '
                             'it sets lodge.audit_chain_repair for its own transaction.';
        END
        $fn$;
    """)
    op.execute("""
        CREATE TRIGGER audit_log_chain_guard_row
        BEFORE UPDATE OR DELETE ON public.audit_log
        FOR EACH ROW EXECUTE FUNCTION public.lodge_audit_log_chain_guard()
    """)
    op.execute("""
        CREATE TRIGGER audit_log_chain_guard_truncate
        BEFORE TRUNCATE ON public.audit_log
        FOR EACH STATEMENT EXECUTE FUNCTION public.lodge_audit_log_chain_guard()
    """)
    # ENABLE ALWAYS keeps the guard firing under session_replication_role =
    # replica, the usual way bulk maintenance skips ordinary triggers.
    op.execute("""
        ALTER TABLE public.audit_log
            ENABLE ALWAYS TRIGGER audit_log_chain_guard_row,
            ENABLE ALWAYS TRIGGER audit_log_chain_guard_truncate
    """)


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS audit_log_chain_guard_truncate ON public.audit_log")
    op.execute("DROP TRIGGER IF EXISTS audit_log_chain_guard_row ON public.audit_log")
    op.execute("DROP FUNCTION IF EXISTS public.lodge_audit_log_chain_guard()")
