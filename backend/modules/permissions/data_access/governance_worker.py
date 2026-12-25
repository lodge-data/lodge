"""Claim governance work and run it, one durable step at a time.

The caller supplies a session factory bound to the system role: the worker
reads every record and writes access tuples, contributions and grants, none of
which the request role may do. Items are leased, so a worker that dies hands its
items to the next drain, and a failing item is retried a bounded number of times
before it is recorded as failed.
"""

from __future__ import annotations

import logging
import uuid
from collections import defaultdict
from collections.abc import Callable
from functools import partial
from typing import Any

from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.db.lock_contention import LockContended
from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access import work
from backend.modules.permissions.data_access.governance_records import (
    process_principal,
    process_records,
)
from backend.modules.permissions.data_access.governance_rules import (
    AwaitingInputApproval,
    Progress,
    apply_rule,
    remove_rule,
)
from backend.modules.permissions.data_access.impact import preview_rule
from backend.modules.permissions.data_access.rule_store import StoredRule, list_rules
from backend.modules.permissions.data_access.work import WorkItem

logger = logging.getLogger(__name__)
SessionFactory = Callable[[], Session]
# Records classified per transaction. Each transaction holds the project's
# access lock (1963), which project writes such as workspace snapshots also
# take, so a batch commits in groups this size instead of all at once.
RECORDS_PER_TRANSACTION = 25
# Relationship rechecks can classify both endpoints and follow related assets.
# Keep their transactions smaller so the project lock turns over while people
# open workspaces and other callers commit project writes.
RELATIONSHIPS_PER_TRANSACTION = 5
# Cap each lease so a drain rechecks priority work, such as an access check,
# after handling this group of items.
BATCH = RECORDS_PER_TRANSACTION


def drain(open_session: SessionFactory, *, max_batches: int = 400) -> int:
    """Run due work until none is left or `max_batches` batches ran; returns items handled.

    Then it finishes waiting deletes and queues the persona checks that are
    due, and runs those too.
    """
    from backend.config import settings
    from backend.modules.permissions.access_changes.cleanup import finish_cleanups
    from backend.modules.permissions.view_as import checks

    handled, batches = _drain_batches(open_session, max_batches)
    finish_cleanups(open_session)
    if checks.schedule_due(open_session, git_sha=settings.git_sha or None):
        handled += _drain_batches(open_session, max_batches - batches)[0]
    return handled


def _drain_batches(open_session: SessionFactory, max_batches: int) -> tuple[int, int]:
    """Run up to `max_batches` batches; returns items handled and batches run.

    Open dependent scans close before every batch. Closing one queues the
    reclassification of the records the change reached, which keep their
    committed requirements meanwhile, so a scan opened during a long drain
    waits one batch to be queued, not the rest of the drain.
    """
    from backend.modules.permissions.data_access.dependent_scans import drain_dependent_scans

    handled = batches = 0
    while batches < max_batches:
        drain_dependent_scans(open_session)
        items = _claim_marked(open_session, work.claim)
        if not items:
            break
        batches += 1
        handled += len(items)
        _run_batch(open_session, items)
    return handled, batches


def _claim_marked(
    open_session: SessionFactory, claim: Callable[[Session, int], list[WorkItem]]
) -> list[WorkItem]:
    """Lease a batch with `claim` and mark the access checks it can change."""
    from backend.modules.permissions.view_as.checks import ACCESS_CHANGING_KINDS, mark_changed

    with open_session() as session:
        items = claim(session, BATCH)
        # Marked with the claim, so a crash mid-batch cannot lose it; the
        # check still waits until this work has finished.
        mark_changed(
            session,
            {
                item.project_id
                for item in items
                if item.project_id is not None and item.kind in ACCESS_CHANGING_KINDS
            },
        )
        session.commit()
    return items


def drain_held_batch(open_session: SessionFactory) -> int:
    """Classify one batch of held records only; returns the number of items handled.

    A hold hides a new or changed record from every reader until this runs, so
    it runs apart from the main drain, where a rule application can occupy a
    drain for an hour. Rule work, grant refreshes and re-checks of records that
    stay visible are left to the main drain.
    """
    items = _claim_marked(open_session, work.claim_held)
    if items:
        _run_batch(open_session, items)
    return len(items)


def run_view_as_job(open_session: SessionFactory, work_id: uuid.UUID) -> bool:
    """Run one view-as step an administrator is waiting on, ahead of every drain.

    A drain reaches it only between other work; this runs exactly the named
    step through the same lease, finish and failure path. Returns False when a
    drain already holds or ran it.
    """
    with open_session() as session:
        item = work.claim_view_as_step(session, work_id)
        session.commit()
    if item is None:
        return False
    _guarded(
        open_session, [item], partial(_run_single, item=item, cache={}, open_session=open_session)
    )
    return True


def run_principal_refreshes(
    open_session: SessionFactory, principal_kind: str, principal_id: str
) -> int:
    """Refresh one principal's grants now, ahead of every drain; returns items run.

    A guest's first sign-in queues a refresh in each project with grant rules,
    and the app's first page waits on it. The same lease, finish and failure
    path as a drain runs them; one a drain already holds is left to it.
    """

    def claim(session: Session, limit: int) -> list[WorkItem]:
        return work.claim_principal_refreshes(session, principal_kind, principal_id, limit)

    items = _claim_marked(open_session, claim)
    _run_batch(open_session, items)
    return len(items)


def _run_batch(open_session: SessionFactory, items: list[WorkItem]) -> None:
    records: dict[tuple[uuid.UUID, str], list[WorkItem]] = defaultdict(list)
    singles: list[WorkItem] = []
    for item in items:
        if item.kind == "record" and item.project_id and item.asset_kind:
            records[(item.project_id, item.asset_kind)].append(item)
        else:
            singles.append(item)
    for (project_id, asset_kind), group in records.items():
        kind = AssetKind(asset_kind)
        size = (
            RELATIONSHIPS_PER_TRANSACTION
            if kind == AssetKind.RELATIONSHIP
            else RECORDS_PER_TRANSACTION
        )
        for start in range(0, len(group), size):
            chunk = group[start : start + size]
            _guarded(
                open_session,
                chunk,
                partial(process_records, project_id=project_id, kind=kind, items=chunk),
            )
    rules_by_project: dict[uuid.UUID, list[StoredRule]] = {}
    for item in singles:
        run_one = partial(_run_single, item=item, cache=rules_by_project, open_session=open_session)
        _guarded(open_session, [item], run_one)


def _run_single(
    session: Session,
    item: WorkItem,
    cache: dict[uuid.UUID, list[StoredRule]],
    open_session: SessionFactory | None = None,
) -> dict[str, Any] | None:
    if item.kind == "principal":
        assert item.project_id is not None
        rules = cache.get(item.project_id)
        if rules is None:
            from backend.modules.permissions.data_access.grants import enabled_grant_rules

            rules = cache[item.project_id] = enabled_grant_rules(session, item.project_id)
        process_principal(session, item, rules)
        return None
    progress = Progress(
        report=lambda processed: work.heartbeat(session, item, processed=processed, cursor=None),
        report_position=lambda processed, position: work.heartbeat(
            session, item, processed=processed, cursor=position
        ),
        commit=session.commit,
        fence=lambda: work.publication_fence(session, item),
        initiator_id=item.requested_by,
    )
    if item.kind == "source_propagate":
        from backend.modules.permissions.data_access.source_generation_work import (
            run_source_generation,
        )

        return run_source_generation(session, item)
    if item.kind == "library_offboard":
        from backend.modules.library.offboarding import run_offboarding

        return run_offboarding(session, item)
    if item.kind == "storage_cleanup":
        from backend.modules.permissions.data_access.table_storage_cleanup import (
            run_table_storage_cleanup,
        )

        return run_table_storage_cleanup(session, item, progress)
    if item.kind == "sharing_apply":
        from backend.modules.permissions.data_access.sharing_apply import apply_sharing

        if open_session is None:
            raise RuntimeError("Sharing application requires an independent control session")
        return apply_sharing(session, item, open_session)
    if item.kind == "input_approve":
        if item.payload.get("sealed_floor_id"):
            from backend.modules.permissions.data_access.sealed_removal import run_sealed_removal

            if open_session is None:
                raise RuntimeError("Sealed removal requires an independent control session")
            return run_sealed_removal(session, item, open_session)
        if item.payload.get("table_row_review_id"):
            from backend.modules.permissions.data_access.table_row_review import approve_table_rows

            return approve_table_rows(session, item, progress)
        if item.payload.get("resolution_review_id"):
            from backend.modules.permissions.data_access.resolution_review_work import (
                run_resolution_review,
            )

            if open_session is None:
                raise RuntimeError("Resolution review requires an independent control session")
            return run_resolution_review(session, item, open_session)
        from backend.modules.permissions.data_access.input_approval_work import approve_inputs

        return approve_inputs(session, item, progress)
    if item.kind == "rule_apply":
        return apply_rule(session, item, progress)
    if item.kind == "rule_remove":
        return remove_rule(session, item, progress)
    if item.kind == "rule_preview":
        if item.payload.get("change_set_id"):
            from backend.modules.permissions.access_changes.preview import preview_change_set

            return preview_change_set(session, item, progress)
        return preview_rule(session, item, progress)
    if item.kind == "check_access":
        if item.payload.get("view_as_session_id"):
            from backend.modules.permissions.view_as.work import run_view_as_step

            return run_view_as_step(session, item)
        if item.payload.get("persona_checks"):
            from backend.modules.permissions.view_as.checks import run_persona_checks

            return run_persona_checks(session, item, progress)
        if item.payload.get("persona_ids"):
            from backend.modules.permissions.view_as.compare import compare_personas

            return compare_personas(session, item, progress)
        if item.payload.get("view"):
            from backend.modules.permissions.access_changes.live import who_sees_what

            return who_sees_what(session, item, progress)
        from backend.modules.permissions.data_access.explain import check_access

        return check_access(session, item)
    raise ValueError(f"unknown governance work kind {item.kind}")


# A lock that was not available (55P03) or a deadlock the database broke
# (40P01) says another writer held what this step needed; it succeeds on retry.
_CONTENTION_CODES = frozenset({"55P03", "40P01"})
AWAITING_DATA_UPDATE = "Waiting for a data update; retrying shortly."


def _lock_conflict(exc: Exception) -> bool:
    return isinstance(exc, LockContended) or (
        isinstance(exc, DBAPIError) and getattr(exc.orig, "pgcode", None) in _CONTENTION_CODES
    )


def _deferral(exc: Exception) -> str | None:
    if isinstance(exc, AwaitingInputApproval):
        return work.AWAITING_INPUT_APPROVAL
    if _lock_conflict(exc):
        return AWAITING_DATA_UPDATE
    return None


def _guarded(
    open_session: SessionFactory,
    items: list[WorkItem],
    run: Callable[[Session], dict[str, Any] | None],
) -> None:
    result: dict[str, Any] | None = None
    try:
        with open_session() as session:
            result = run(session)
            for item in items:
                work.finish(session, item, result)
            session.commit()
    except Exception as exc:  # noqa: BLE001 - recorded on the item, retried by lease
        if _lock_conflict(exc) and len(items) > 1:
            # The failed transaction has rolled back. Split around busy records
            # while retaining batched classification for the unlocked groups.
            middle = len(items) // 2
            _run_batch(open_session, items[:middle])
            _run_batch(open_session, items[middle:])
            return
        reason = _deferral(exc)
        if reason is not None:
            with open_session() as session:
                for item in items:
                    work.defer(session, item, reason)
                session.commit()
            logger.info("Access governance deferred %d item(s): %s", len(items), reason)
            return
        logger.exception("access governance work failed: %s", [str(i.id) for i in items])
        with open_session() as session:
            for item in items:
                work.fail(session, item, f"{type(exc).__name__}: {exc}")
            session.commit()


__all__ = ["drain", "drain_held_batch", "list_rules", "run_view_as_job"]
