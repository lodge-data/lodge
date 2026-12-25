"""A person's save stops waiting for the project's background work.

Every save by someone who may change access inputs, and every field edit by
anyone, took the project access lock (``hashtextextended(project, 1963)``)
exclusively. A source refresh and an access recalculation hold that lock for
their whole transaction, so the save waited for them: 1.5 seconds on average in
production, and it deadlocked when they met in the opposite order.

The save needed three things from that lock, and now takes each on its own:

* the access rules it checked stay current until it commits: a shared policy
  lock (1966) that a rule change takes exclusively only while it commits;
* a record it links to keeps the access requirement the link inherits: a shared
  lock on that record (1964), which a recalculation already takes exclusively;
* a grant refresh it queues runs after it commits: one queued row per
  transaction instead of one shared row.

Announcing a change on the project's live stream was the other half of the
deadlock. Its lock (``<project>:<branch>``, seed 0) was held from the first event
of a transaction to its end. The final sequence is now allocated by a deferred
trigger, so the lock is held only while a transaction commits.

Two receivers are patched in place, as 0908 did, so earlier patches to the same
functions are kept: the profile edit receiver, and the identifier guard when the
save already holds the shared locks.

Revision ID: 0971_person_write_locks
Revises: 0970_person_over_hand_edit
"""

from __future__ import annotations

from pathlib import Path

import sqlalchemy as sa
from alembic import op

from backend.migrations.concurrent_indexes import (
    LONG_BUILD_LOCK_TIMEOUT_MS,
    drop_index_concurrently,
    ensure_index_concurrently,
)
from backend.migrations.lock_retry import execute_with_lock_retries

revision = "0971_person_write_locks"
down_revision = "0970_person_over_hand_edit"
branch_labels = None
depends_on = None

_SQL = Path(__file__).parents[1] / "sql" / "0971_person_write_locks.sql"

_PROFILE_FUNCTION = "public.lodge_patch_current_profile(text,text,text)"
_PROFILE_EXCLUSIVE = "    PERFORM pg_advisory_xact_lock(hashtextextended(project::text,1963));\n"
_PROFILE_SHARED = (
    "    PERFORM public.lodge_share_access_inputs(project,'entity',"
    "ARRAY[(claim->>'entity')::uuid],NULL);\n"
)
# The edit leaves the record's key alone, so a refresh that links to the record,
# which shares only that key, does not hold the edit up.
_PROFILE_ROW = "WHERE id=(claim->>'entity')::uuid AND project_id=project FOR UPDATE;"
_PROFILE_ROW_KEY_FREE = _PROFILE_ROW.replace("FOR UPDATE", "FOR NO KEY UPDATE")

_IDENTIFIER_FUNCTION = "lodge_private.guard_identifier_input_statement()"
_IDENTIFIER_EXCLUSIVE = (
    "        PERFORM pg_advisory_xact_lock(hashtextextended(changed.project_id::text,1963));\n"
)
_IDENTIFIER_SHARED = (
    "        IF NOT lodge_private.shares_access_inputs(changed.project_id) THEN\n"
    "            PERFORM pg_advisory_xact_lock("
    "hashtextextended(changed.project_id::text,1963));\n"
    "        END IF;\n"
)

_PENDING_INDEX = "ux_access_work_pending_principal"
_WRITER_INDEX = "ux_access_work_pending_principal_writer"
_QUEUED_PRINCIPALS = "kind = 'principal' AND status = 'queued'"

# A rule that reads no records, as every sharing rule, cannot change what a save
# must prove, so sharing an item never takes the policy lock.
_READS_RECORDS = (
    "cardinality({row}.watch_kinds) > 0 OR "
    "jsonb_path_exists({row}.definition, '$.** ? (@.domain == \"lineage\")')"
)
_OLD, _NEW = _READS_RECORDS.format(row="OLD"), _READS_RECORDS.format(row="NEW")
_RULE_COMMIT = "lodge_private.commit_access_rule_change()"
# Name, table, event, condition and function of each commit-time trigger.
_COMMIT_TRIGGERS = (
    ("lodge_access_rule_committed", "access_rules", "INSERT", f"WHEN ({_NEW})", _RULE_COMMIT),
    (
        "lodge_access_rule_change_committed",
        "access_rules",
        "UPDATE OF kind, enabled, definition, watch_kinds, version",
        f"WHEN ({_OLD} OR {_NEW})",
        _RULE_COMMIT,
    ),
    (
        "lodge_access_rule_removal_committed",
        "access_rules",
        "DELETE",
        f"WHEN ({_OLD})",
        _RULE_COMMIT,
    ),
    (
        "lodge_operational_map_event_committed",
        "operational_map_events",
        "INSERT",
        "",
        "lodge_private.commit_operational_map_event()",
    ),
)

_DROP = """
DROP FUNCTION IF EXISTS lodge_private.commit_operational_map_event();
DROP FUNCTION IF EXISTS lodge_private.commit_access_rule_change();
DROP FUNCTION IF EXISTS lodge_private.shares_access_inputs(uuid);
DROP FUNCTION IF EXISTS public.lodge_share_access_inputs(uuid,text,uuid[],uuid[]);
CREATE OR REPLACE FUNCTION lodge_private.enqueue_principal_work(
    p_tenant uuid, p_project uuid, p_kind text, p_id text
) RETURNS void
LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
    INSERT INTO public.access_work(tenant_id, project_id, kind, principal_kind, target_id)
    SELECT p.tenant_id, p.id, 'principal', p_kind, p_id FROM public.projects p
    WHERE (p_project IS NULL OR p.id = p_project)
      AND p.tenant_id IS NOT DISTINCT FROM coalesce(p_tenant, p.tenant_id)
      AND EXISTS (SELECT 1 FROM public.access_rules r
                  WHERE r.project_id = p.id AND r.enabled AND r.kind = 'grant')
    ON CONFLICT DO NOTHING
$fn$;
DELETE FROM public.access_work later USING public.access_work kept
WHERE later.kind = 'principal' AND later.status = 'queued'
  AND kept.kind = 'principal' AND kept.status = 'queued'
  AND kept.project_id = later.project_id
  AND kept.principal_kind IS NOT DISTINCT FROM later.principal_kind
  AND kept.target_id IS NOT DISTINCT FROM later.target_id
  AND (kept.created_at, kept.id) < (later.created_at, later.id);
"""


def _replace_once(function: str, before: str, after: str) -> None:
    op.execute(
        f"""
        DO $patch$
        DECLARE definition text;
        BEGIN
            definition:=pg_get_functiondef('{function}'::regprocedure);
            -- A downgrade that stopped halfway already made this change.
            IF strpos(definition,$before${before}$before$)=0
                    AND strpos(definition,$after${after}$after$)>0 THEN
                RETURN;
            END IF;
            IF (length(definition)-length(replace(definition,$before${before}$before$,'')))
                    <> length($before${before}$before$) THEN
                RAISE EXCEPTION 'Canonical definition of {function} changed';
            END IF;
            EXECUTE replace(definition,$before${before}$before$,$after${after}$after$);
        END
        $patch$;
        """
    )


def _principal_index(name: str, *writer: str) -> None:
    ensure_index_concurrently(
        op,
        index_name=name,
        table_name="access_work",
        columns=[
            "project_id",
            sa.text("coalesce(principal_kind, '')"),
            sa.text("coalesce(target_id, '')"),
            *(sa.text(expression) for expression in writer),
        ],
        expected_fragments=("unique", "coalesce(target_id"),
        unique=True,
        where=sa.text(_QUEUED_PRINCIPALS),
        build_lock_timeout_ms=LONG_BUILD_LOCK_TIMEOUT_MS,
    )


def _commit_trigger(name: str, table: str, event: str, condition: str, function: str) -> str:
    """One step that adds the trigger unless a failed run already did."""
    return f"""
        DO $step$ BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname = '{name}'
                AND tgrelid = 'public.{table}'::regclass) THEN
                CREATE CONSTRAINT TRIGGER {name} AFTER {event} ON public.{table}
                DEFERRABLE INITIALLY DEFERRED FOR EACH ROW {condition}
                EXECUTE FUNCTION {function};
            END IF;
        END $step$;
    """


def upgrade() -> None:
    # The queue is written continuously, so its index is swapped online. Until
    # the old one is gone, a second transaction's row simply is not inserted, as
    # before this migration.
    _principal_index(_WRITER_INDEX, "coalesce((payload ->> 'writer_xact'), '')")
    drop_index_concurrently(op, _PENDING_INDEX, attempts=60)
    execute_with_lock_retries(
        op, [_SQL.read_text(), *(_commit_trigger(*t) for t in _COMMIT_TRIGGERS)]
    )
    _replace_once(_PROFILE_FUNCTION, _PROFILE_EXCLUSIVE, _PROFILE_SHARED)
    _replace_once(_PROFILE_FUNCTION, _PROFILE_ROW, _PROFILE_ROW_KEY_FREE)
    _replace_once(_IDENTIFIER_FUNCTION, _IDENTIFIER_EXCLUSIVE, _IDENTIFIER_SHARED)


def downgrade() -> None:
    _replace_once(_IDENTIFIER_FUNCTION, _IDENTIFIER_SHARED, _IDENTIFIER_EXCLUSIVE)
    _replace_once(_PROFILE_FUNCTION, _PROFILE_ROW_KEY_FREE, _PROFILE_ROW)
    _replace_once(_PROFILE_FUNCTION, _PROFILE_SHARED, _PROFILE_EXCLUSIVE)
    execute_with_lock_retries(
        op,
        [
            *(f"DROP TRIGGER IF EXISTS {name} ON {table}" for name, table, *_ in _COMMIT_TRIGGERS),
            _DROP,
        ],
    )
    _principal_index(_PENDING_INDEX)
    drop_index_concurrently(op, _WRITER_INDEX, attempts=60)
