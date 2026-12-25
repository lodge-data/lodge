"""The governance work queue: what the worker must recompute, and its progress.

Request handlers and database triggers append work. The governance worker claims
it under a lease, applies it with system access, and records the outcome. A rule
application is durable, so an administrator sees its progress and can cancel it.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Literal, cast

from sqlalchemy import text
from sqlmodel import Session

from backend.modules.permissions.data_access.principal_work import drop_covered_refreshes

WorkKind = Literal[
    "record",
    "principal",
    "rule_apply",
    "rule_remove",
    "rule_preview",
    "check_access",
    "input_approve",
    "storage_cleanup",
    "sharing_apply",
    "source_propagate",
    "library_offboard",
]
LEASE = timedelta(minutes=5)
MAX_ATTEMPTS = 5
# Recorded on a rule application that stepped aside until its input approval completes.
AWAITING_INPUT_APPROVAL = "Waiting for input approval; applying after it."
# Superseded work is cancelled, not run: a rule edited twice applies once.
_SUPERSEDABLE = ("rule_apply", "rule_remove")
# Short refreshes lease in batches. Every other kind is a durable job that can
# run for minutes and heartbeats only while it runs, so it leases alone.
_BATCHED = ("record", "principal")
# Jobs a person started and is watching (a view-as session, an access check, a
# rule preview). Each runs in well under a second, so it is leased ahead of
# background refreshes instead of waiting behind one that is held up.
_ASKED = ("check_access", "rule_preview")
# Queued refreshes of held records. A hold is the only thing that hides a
# record while access is recomputed (migration 0888): every other queued
# refresh re-checks a record that stays visible under its committed
# requirement. So held records are classified before older re-checks.
#
# A queued check names a held record by its instance or by its target, so each
# hold gives two candidate keys. They are listed as rows, deduplicated, and each
# probes ux_access_work_pending_record by equality. Writing the match as
# ``w.target_id IN (instance, target)`` instead let the planner walk the whole
# queue in created_at order and re-filter every hold of the project per queued
# row, which can outlast the held-record drain's time limit.
# Deduplicating the keys also leases a record once when several rules hold it.
_HELD_KEYS = (
    "SELECT DISTINCT h.project_id, h.target_kind, k.target_id "
    "FROM lodge_private.access_record_holds h CROSS JOIN LATERAL (VALUES "
    "(CAST(h.instance_id AS text)), (CAST(h.target_id AS text))) AS k(target_id)"
)
#: A queued check ``w`` of a held record: what ``claim_held`` leases, and what
#: the scheduler's hold loop probes before it sends a held-record drain.
HELD_CHECK_JOIN = (
    f"({_HELD_KEYS}) held JOIN access_work w "
    "ON w.project_id = held.project_id AND w.kind = 'record' AND w.status = 'queued' "
    "AND w.asset_kind = held.target_kind AND w.target_id = held.target_id"
)
_HELD_REFRESHES = (
    f"SELECT w.id FROM {HELD_CHECK_JOIN} "
    "ORDER BY w.created_at LIMIT :limit FOR UPDATE OF w SKIP LOCKED"
)
# Queued refreshes that can change what someone sees, read from
# ix_access_work_urgent: a person's grants, which keep their committed keys
# until the refresh, and a record a write reached, which keeps its committed
# requirement until its re-check (migration 0888). They go after held records
# and ahead of re-checks of records whose own update no rule reads.
_URGENT_REFRESHES = (
    "SELECT w.id FROM access_work w WHERE w.status = 'queued' "
    "AND (w.kind = 'principal' OR (w.kind = 'record' AND w.payload ? 'reached')) "
    "AND w.id <> ALL(CAST(:taken AS uuid[])) "
    "ORDER BY w.created_at LIMIT :limit FOR UPDATE SKIP LOCKED"
)
# Due work: queued, or leased by a worker that stopped renewing. A storage
# cleanup waits for the transaction that allocated its object; a rule change
# waits while another application of the same rule is still running.
_DUE = (
    "(w.status = 'queued' OR (w.status = 'running' AND w.lease_until < now())) "
    "AND NOT (w.kind='storage_cleanup' AND w.payload ? 'allocation_id' AND EXISTS("
    "SELECT 1 FROM pg_locks owner_lock WHERE "
    "owner_lock.pid=(w.payload->>'owner_backend')::int "
    "AND owner_lock.locktype='transactionid' "
    "AND owner_lock.mode='ExclusiveLock' AND owner_lock.granted "
    "AND owner_lock.transactionid::text="
    "(((w.payload->>'owner_transaction')::bigint % 4294967296)::text) "
    "AND lodge_private.object_allocation_owner_active("
    "(w.payload->>'owner_transaction')::xid8))) "
    f"AND NOT (w.kind IN {_SUPERSEDABLE} AND EXISTS ("
    "SELECT 1 FROM access_work other WHERE other.project_id = w.project_id "
    "AND other.rule_id = w.rule_id AND other.id <> w.id "
    f"AND other.kind IN {_SUPERSEDABLE} "
    "AND other.status IN ('running', 'cancelling') AND other.lease_until >= now()))"
)


def rule_applying_sql(alias: str) -> str:
    """SQL that is true while the rule `alias` names is not yet in force everywhere.

    That is a saved version not applied to every record, or a data change whose
    dependent records are still being found (migration 0823).
    """
    return (
        f"({alias}.applied_version <> {alias}.version OR EXISTS (SELECT 1 FROM "
        f"lodge_private.access_dependent_scans scan WHERE scan.rule_id = {alias}.id))"
    )


@dataclass(frozen=True)
class WorkItem:
    id: uuid.UUID
    tenant_id: uuid.UUID | None
    project_id: uuid.UUID | None
    kind: str
    asset_kind: str | None
    target_id: str | None
    principal_kind: str | None
    rule_id: uuid.UUID | None
    payload: dict[str, Any]
    processed: int
    total: int | None
    cursor: str | None
    attempts: int
    requested_by: uuid.UUID | None


def enqueue_rule_change(
    session: Session,
    project_id: uuid.UUID,
    rule_id: uuid.UUID,
    kind: Literal["rule_apply", "rule_remove"],
    requested_by: uuid.UUID | None,
    rule_kind: str,
) -> uuid.UUID:
    session.execute(
        text(
            "UPDATE access_work SET status = 'cancelling' WHERE rule_id = :rule "
            "AND kind = ANY(:kinds) AND status = 'running'"
        ),
        {"rule": rule_id, "kinds": list(_SUPERSEDABLE)},
    )
    session.execute(
        text(
            "UPDATE access_work SET status = 'cancelled', finished_at = now() WHERE rule_id = "
            ":rule "
            "AND kind = ANY(:kinds) AND status = 'queued'"
        ),
        {"rule": rule_id, "kinds": list(_SUPERSEDABLE)},
    )
    return _insert(
        session,
        project_id,
        kind,
        rule_id=rule_id,
        payload={"rule_kind": rule_kind},
        requested_by=requested_by,
    )


def enqueue_rule_reapply(
    session: Session,
    project_id: uuid.UUID,
    rule_id: uuid.UUID,
    requested_by: uuid.UUID | None,
    rule_kind: str,
) -> uuid.UUID:
    """Apply an unchanged rule once more, after any application already running.

    New input approvals change what an unchanged rule admits, not the rule.
    An application in progress stays valid and keeps going, and one queued
    application covers every approval completed before it starts, so a burst
    of approvals reapplies a rule at most twice instead of restarting it for
    each approval. An application that stepped aside to wait for an input
    approval restarts from the beginning when it next runs, so it is made due
    now instead of being followed by another.
    """
    queued = session.scalar(
        text(
            "SELECT id FROM access_work WHERE project_id = :project AND rule_id = :rule "
            "AND kind = 'rule_apply' AND status = 'queued' ORDER BY created_at LIMIT 1"
        ),
        {"project": project_id, "rule": rule_id},
    )
    if queued is not None:
        return cast(uuid.UUID, queued)
    waiting = session.scalar(
        text(
            "UPDATE access_work SET lease_until = clock_timestamp() - interval '1 millisecond' "
            "WHERE id = (SELECT id FROM access_work WHERE project_id = :project "
            "AND rule_id = :rule AND kind = 'rule_apply' AND status = 'running' "
            "AND error = :waiting ORDER BY created_at LIMIT 1) RETURNING id"
        ),
        {"project": project_id, "rule": rule_id, "waiting": AWAITING_INPUT_APPROVAL},
    )
    if waiting is not None:
        return cast(uuid.UUID, waiting)
    return _insert(
        session,
        project_id,
        "rule_apply",
        rule_id=rule_id,
        payload={"rule_kind": rule_kind},
        requested_by=requested_by,
    )


def enqueue_job(
    session: Session,
    project_id: uuid.UUID,
    kind: Literal["rule_preview", "check_access"],
    payload: dict[str, Any],
    requested_by: uuid.UUID | None,
) -> uuid.UUID:
    return _insert(session, project_id, kind, payload=payload, requested_by=requested_by)


def _insert(
    session: Session,
    project_id: uuid.UUID,
    kind: str,
    *,
    rule_id: uuid.UUID | None = None,
    payload: dict[str, Any],
    requested_by: uuid.UUID | None,
) -> uuid.UUID:
    work_id = uuid.uuid4()
    if kind in _ASKED and requested_by is not None:
        from backend.modules.permissions.data_access.configuration_writes import (
            authorize_configuration_write,
        )

        authorize_configuration_write(
            session, project_id, requested_by, operation="jobs", targets=[str(work_id)]
        )
    return cast(
        uuid.UUID,
        session.execute(
            text(
                "INSERT INTO access_work(id, tenant_id, project_id, kind, "
                "rule_id, payload, requested_by) "
                "SELECT :work_id, tenant_id, id, :kind, :rule, CAST(:payload AS jsonb), :actor "
                "FROM projects WHERE id = :project RETURNING id"
            ),
            {
                "work_id": work_id,
                "kind": kind,
                "rule": rule_id,
                "payload": json.dumps(payload),
                "actor": requested_by,
                "project": project_id,
            },
        ).scalar_one(),
    )


_ITEM_COLUMNS = (
    "id, tenant_id, project_id, kind, asset_kind, target_id, principal_kind, rule_id, "
    "payload, processed, total, cursor, attempts, requested_by"
)


def claim(session: Session, limit: int) -> list[WorkItem]:
    """Lease due work, skipping items another worker holds.

    A job a person started and is waiting on goes first; then the oldest work.
    When that is a refresh, refreshes lease in a batch of up to `limit`: held
    records first, then grant refreshes and re-checks of records a write
    reached, then the oldest refreshes. Any other job leases alone: a batch
    runs its items one after another, so a long job leased with others would
    sit with an expiring lease, read as running while it waited, and be leased
    again by a second worker.
    """
    session.execute(
        text(
            "UPDATE access_work SET status = 'cancelled', finished_at = now(), lease_until = NULL "
            "WHERE status = 'cancelling' AND lease_until < now()"
        )
    )
    asked = _oldest_due(
        session,
        "AND w.kind = ANY(:asked) AND w.requested_by IS NOT NULL",
        {"asked": list(_ASKED)},
    )
    if asked is not None:
        return _lease(session, [asked.id])
    head = _oldest_due(session)
    if head is None:
        return []
    if head.kind not in _BATCHED:
        # Durable jobs keep oldest-first order, so a steady stream of refreshes
        # never starves a rule application.
        return _lease(session, [head.id])
    batch = list(session.execute(text(_HELD_REFRESHES), {"limit": limit}).scalars())
    if len(batch) < limit:
        # A row this transaction already locked is not skipped by SKIP LOCKED,
        # so each later tier excludes what is already taken.
        batch += session.execute(
            text(_URGENT_REFRESHES), {"taken": batch, "limit": limit - len(batch)}
        ).scalars()
    if len(batch) < limit and head.id not in batch:
        batch.append(head.id)
    if len(batch) < limit:
        batch += session.execute(
            text(
                f"SELECT w.id FROM access_work w WHERE w.kind = ANY(:batched) AND {_DUE} "
                "AND w.id <> ALL(CAST(:taken AS uuid[])) "
                "ORDER BY w.created_at LIMIT :limit FOR UPDATE SKIP LOCKED"
            ),
            {"batched": list(_BATCHED), "taken": batch, "limit": limit - len(batch)},
        ).scalars()
    return _lease(session, batch)


def claim_held(session: Session, limit: int) -> list[WorkItem]:
    """Lease only the queued checks of held records, oldest first.

    A held record is hidden from every reader until it is classified, so these
    run on their own lane (``drain_held``) and never wait behind a rule
    application or a refresh of a record that stays visible meanwhile.
    """
    return _lease(session, list(session.execute(text(_HELD_REFRESHES), {"limit": limit}).scalars()))


def claim_view_as_step(session: Session, work_id: uuid.UUID) -> WorkItem | None:
    """Lease the named view-as step when it is still due; None when a drain has it or it ran."""
    due = _oldest_due(
        session,
        "AND w.id = :id AND w.kind = 'check_access' AND w.payload ? 'view_as_session_id'",
        {"id": work_id},
    )
    return _lease(session, [due.id])[0] if due is not None else None


def claim_principal_refreshes(
    session: Session, principal_kind: str, principal_id: str, limit: int
) -> list[WorkItem]:
    """Lease the principal's due grant refreshes, one per project, oldest first.

    Empty when a drain already holds them or they ran.
    """
    due = session.execute(
        text(
            f"SELECT w.id FROM access_work w WHERE {_DUE} AND w.kind = 'principal' "
            "AND w.principal_kind = :kind AND w.target_id = :id "
            "ORDER BY w.created_at LIMIT :limit FOR UPDATE SKIP LOCKED"
        ),
        {"kind": principal_kind, "id": principal_id, "limit": limit},
    ).scalars()
    return _lease(session, list(due))


def _oldest_due(session: Session, condition: str = "", params: dict[str, Any] | None = None):
    """The oldest due item matching `condition`, locked; reads ix_access_work_queue in order."""
    return session.execute(
        text(
            f"SELECT w.id, w.kind FROM access_work w WHERE {_DUE} {condition} "
            "ORDER BY w.created_at LIMIT 1 FOR UPDATE SKIP LOCKED"
        ),
        params or {},
    ).one_or_none()


def _lease(session: Session, ids: list[uuid.UUID]) -> list[WorkItem]:
    if ids:
        drop_covered_refreshes(session, ids)
    rows = session.execute(
        text(
            "UPDATE access_work SET status = 'running', attempts = attempts + 1, "
            "started_at = coalesce(started_at, now()), "
            "lease_until = now() + CAST(:lease AS interval) "
            f"WHERE id = ANY(:ids) RETURNING {_ITEM_COLUMNS}"
        ),
        {"lease": f"{int(LEASE.total_seconds())} seconds", "ids": ids},
    )
    return [WorkItem(*row) for row in rows]


def publication_fence(session: Session, item: WorkItem) -> bool:
    """Keep the current lease/cancel row locked through a final publication commit."""
    return bool(
        session.scalar(
            text(
                "SELECT status='running' AND attempts=:attempt AND "
                "lease_until>statement_timestamp() FROM access_work WHERE id=:id FOR UPDATE"
            ),
            {"id": item.id, "attempt": item.attempts},
        )
    )


def heartbeat(session: Session, item: WorkItem, *, processed: int, cursor: str | None) -> bool:
    """Extend the lease and record progress. False when the item was cancelled."""
    status = session.execute(
        text(
            "UPDATE access_work SET processed = :processed, cursor = :cursor, "
            "lease_until = now() + CAST(:lease AS interval) WHERE id = :id AND "
            "attempts=:attempt AND lease_until>statement_timestamp() RETURNING status"
        ),
        {
            "processed": processed,
            "cursor": cursor,
            "lease": f"{int(LEASE.total_seconds())} seconds",
            "id": item.id,
            "attempt": item.attempts,
        },
    ).scalar()
    return status == "running"


def set_total(session: Session, item: WorkItem, total: int) -> None:
    """Record how much work the item expects, so progress reads as "N of M"."""
    session.execute(
        text("UPDATE access_work SET total = :total WHERE id = :id AND attempts = :attempt"),
        {"total": total, "id": item.id, "attempt": item.attempts},
    )


def finish(session: Session, item: WorkItem, result: dict[str, Any] | None = None) -> None:
    """Record success. Transient work (a record, a principal) leaves no row behind."""
    if item.kind in ("record", "principal"):
        session.execute(
            text(
                "DELETE FROM access_work WHERE id=:id AND attempts=:attempt "
                "AND lease_until>statement_timestamp()"
            ),
            {"id": item.id, "attempt": item.attempts},
        )
        return
    session.execute(
        text(
            "UPDATE access_work SET status = CASE WHEN status = 'cancelling' OR :cancelled "
            "THEN 'cancelled' "
            "ELSE 'succeeded' END, result = CAST(:result AS jsonb), finished_at = now(), "
            "lease_until = NULL WHERE id = :id AND attempts=:attempt "
            "AND status IN ('running','cancelling') AND lease_until>statement_timestamp()"
        ),
        {
            "result": json.dumps(result) if result is not None else None,
            "id": item.id,
            "attempt": item.attempts,
            "cancelled": bool(result and result.get("cancelled")),
        },
    )


def defer(session: Session, item: WorkItem, reason: str) -> None:
    """Retry shortly without consuming the failure budget or the lease identity."""
    if item.kind == "record" and _merge_into_queued_record(session, item):
        return
    session.execute(
        text(
            "UPDATE access_work SET status=CASE WHEN status='cancelling' THEN 'cancelled' "
            "ELSE 'running' END,retry_attempt_base=retry_attempt_base+1,"
            "lease_until=CASE WHEN status='cancelling' THEN NULL "
            "ELSE clock_timestamp()+interval '5 seconds' END,"
            "finished_at=CASE WHEN status='cancelling' THEN clock_timestamp() END,"
            "error=CASE WHEN status='cancelling' THEN NULL "
            "ELSE :reason END "
            "WHERE id=:id AND attempts=:attempt AND status IN ('running','cancelling') "
            "AND lease_until>statement_timestamp()"
        ),
        {"id": item.id, "attempt": item.attempts, "reason": reason},
    )


def _merge_into_queued_record(session: Session, item: WorkItem) -> bool:
    """Fold a deferred record check into a newer queued check of the same record.

    The queued check reads the record's current state, so it covers this one.
    It keeps a full expansion and the `reached` mark if either check had them.
    """
    return bool(
        session.scalar(
            text(
                "WITH queued AS (SELECT id FROM access_work WHERE kind='record' "
                "AND status='queued' AND project_id=:project AND asset_kind=:kind "
                "AND target_id=:target FOR UPDATE SKIP LOCKED), "
                "mine AS (DELETE FROM access_work WHERE id=:id AND attempts=:attempt "
                "AND status='running' AND lease_until>statement_timestamp() "
                "AND EXISTS(SELECT 1 FROM queued) RETURNING payload) "
                "UPDATE access_work w SET payload=(w.payload||CASE WHEN mine.payload ? 'reached' "
                "THEN '{\"reached\": true}'::jsonb ELSE '{}'::jsonb END)"
                "-CASE WHEN coalesce((mine.payload->>'expand')::boolean,true) "
                "THEN 'expand' ELSE '' END FROM queued, mine WHERE w.id=queued.id RETURNING true"
            ),
            {
                "project": item.project_id,
                "kind": item.asset_kind,
                "target": item.target_id,
                "id": item.id,
                "attempt": item.attempts,
            },
        )
    )


def fail(session: Session, item: WorkItem, error: str) -> None:
    session.execute(
        text(
            "INSERT INTO lodge_private.access_work_diagnostics(work_id,"
            "error_text) VALUES (:id,:error)"
        ),
        {"id": item.id, "error": error},
    )
    status = session.execute(
        text(
            "UPDATE access_work SET status = CASE WHEN status='cancelling' THEN 'cancelled' "
            "WHEN attempts-retry_attempt_base>=:maximum THEN 'failed' ELSE 'queued' END, "
            "error = :error, lease_until = NULL, "
            "finished_at = CASE WHEN attempts-retry_attempt_base>=:maximum "
            "OR status='cancelling' THEN now() END "
            "WHERE id = :id AND attempts=:attempt AND status IN ('running','cancelling') "
            "AND lease_until>statement_timestamp() RETURNING status"
        ),
        {
            "maximum": MAX_ATTEMPTS,
            "error": "Processing failed. Retry or ask an administrator to inspect this job.",
            "id": item.id,
            "attempt": item.attempts,
        },
    ).scalar()
    if status == "failed":
        _close_on_failure(session, item)


def _close_on_failure(session: Session, item: WorkItem) -> None:
    """Hide what a refresh that gave up would have rechecked.

    Readers keep a record's committed requirement and a person's committed
    grants while a refresh is queued (migration 0888). That is safe only while
    the refresh will run, so a refresh that has failed for good closes access
    instead: the record is held until a later refresh classifies it, and the
    person loses the keys grant rules gave them until a later refresh restores
    exactly what the rules give.
    """
    if item.project_id is None:
        return
    if item.kind == "record" and item.asset_kind and item.target_id:
        session.execute(
            text("SELECT lodge_private.hold_access_record(:project, :kind, CAST(:id AS uuid))"),
            {"project": item.project_id, "kind": item.asset_kind, "id": item.target_id},
        )
    elif item.kind == "principal":
        session.execute(
            text(
                "DELETE FROM access_principal_grants g USING access_rules r "
                "WHERE r.id = g.source_id AND r.project_id = g.project_id AND r.kind = 'grant' "
                "AND g.project_id = :project "
                "AND (CAST(:principal_kind AS text) IS NULL OR g.principal_kind = :principal_kind) "
                "AND (CAST(:principal_id AS text) IS NULL OR g.principal_id = :principal_id)"
            ),
            {
                "project": item.project_id,
                "principal_kind": item.principal_kind,
                "principal_id": item.target_id,
            },
        )


def cancel(session: Session, project_id: uuid.UUID, work_id: uuid.UUID) -> bool:
    return bool(
        session.execute(
            text(
                "UPDATE access_work SET status = CASE WHEN status = 'queued' THEN 'cancelled' "
                "ELSE 'cancelling' END, finished_at = CASE WHEN status = 'queued' THEN now() END "
                "WHERE id = :id AND project_id = :project AND status IN ('queued', 'running') "
                "AND kind IN ('rule_apply', 'rule_remove', 'rule_preview', "
                "'check_access', 'input_approve', 'storage_cleanup','sharing_apply',"
                "'source_propagate', 'library_offboard') RETURNING 1"
            ),
            {"id": work_id, "project": project_id},
        ).scalar()
    )


def get_job(session: Session, project_id: uuid.UUID, work_id: uuid.UUID) -> dict[str, Any] | None:
    row = (
        session.execute(
            text(
                "SELECT id, kind, rule_id, status, processed, total, result, error, created_at, "
                "finished_at FROM access_work WHERE id = :id AND project_id = :project "
                "AND kind IN ('rule_apply', 'rule_remove', 'rule_preview', "
                "'check_access', 'input_approve', 'storage_cleanup','sharing_apply',"
                "'source_propagate', 'library_offboard')"
            ),
            {"id": work_id, "project": project_id},
        )
        .mappings()
        .one_or_none()
    )
    return dict(row) if row else None


def retry(session: Session, project_id: uuid.UUID, work_id: uuid.UUID) -> bool:
    """Retry failed or cancelled work from its original complete input."""
    return bool(
        session.execute(
            text(
                "UPDATE access_work SET status='queued', retry_attempt_base=attempts, "
                "error=NULL, lease_until=NULL, "
                "finished_at=NULL, started_at=NULL, processed=0, total=NULL, "
                "cursor=NULL, result=NULL "
                "WHERE id=:id AND project_id=:project AND status IN "
                "('failed','cancelled') AND (kind<>'source_propagate' OR "
                "lodge_access_retry_generation_current(id)) RETURNING 1"
            ),
            {"id": work_id, "project": project_id},
        ).scalar()
    )


def list_jobs(
    session: Session, project_id: uuid.UUID, *, limit: int, offset: int
) -> dict[str, Any]:
    rows = (
        session.execute(
            text(
                "SELECT w.id,w.kind,w.status,w.processed,w.total,w.rule_id,"
                "r.name AS rule_name,w.error, "
                "w.created_at,w.finished_at,count(*) OVER() AS full_count "
                "FROM access_work w LEFT JOIN access_rules r ON r.id=w.rule_id "
                "WHERE w.project_id=:project ORDER BY w.created_at DESC LIMIT :limit OFFSET :offset"
            ),
            {"project": project_id, "limit": limit, "offset": offset},
        )
        .mappings()
        .all()
    )
    return {
        "jobs": [{k: v for k, v in row.items() if k != "full_count"} for row in rows],
        "total": rows[0]["full_count"] if rows else 0,
    }
