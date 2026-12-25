"""Cancellation transitions for tabular materialization runs.

Keeping cancellation beside the queue/claim module would make that lifecycle
module grow past the source-size limit.  These functions remain the stable
materialization-specific API; ``async_runs`` re-exports them for callers.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any, Callable

from sqlalchemy import text
from sqlmodel import col, select

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.runtime import Refused, RunLeaseLost, delivery_outcome
from backend.core.runtime import cancel_run as cancel_run_fenced
from backend.models.base import utcnow
from backend.models.tables.tabular_ontology import (
    MATERIALIZATION_RUN_STATUSES,
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.projection.materialization_deterministic_failure import (
    deterministic_failure_hold,
)
from backend.modules.ontology.projection.materialization_projection_terminal import (
    close_terminal_materialization_projection,
)
from backend.modules.ontology.projection.materialization_run_kind import (
    MATERIALIZATION_RUN_KIND,
)

logger = logging.getLogger(__name__)
BOUNDED_RECOVERY_OPTION = "bounded_recovery"


class MaterializationRefreshPaused(ValueError):
    """An operator pause, a cancellation or unfinished bounded recovery holds
    automatic refresh."""


CANCELLATION_HOLD_MESSAGE = (
    "Automatic materialization of this mapping is paused because its last run was "
    "cancelled. Start a materialization of the mapping to resume automatic runs."
)
AUTOMATIC_REFRESH_PAUSED_MESSAGE = (
    "Automatic materialization of this mapping is paused by an operator; resume it, "
    "or start a manual materialization."
)


def lock_mapping_admission(session: Any, mapping_id: uuid.UUID) -> None:
    """Serialize admitting runs of one mapping until this transaction ends.

    Enqueueing takes it before choosing to queue a run, and pausing takes it
    before cancelling the queued ones, so neither can interleave with the
    other.
    """

    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"tabular-materialization:mapping:{mapping_id}"},
    )


def require_automatic_refresh_allowed(
    latest: TabularOntologyMaterializationRun | None,
    *,
    trigger_kind: str,
    session: Any,
    mapping: TabularOntologyMapping | None = None,
) -> None:
    if trigger_kind == "manual":
        return
    if mapping is not None:
        # The caller holds the mapping's admission lock, which a pause also
        # takes. Re-read the flag under it: the caller may have loaded the
        # mapping before a pause committed.
        session.refresh(mapping, attribute_names=["automatic_refresh_paused_at"])
        if mapping.automatic_refresh_paused_at is not None:
            raise MaterializationRefreshPaused(AUTOMATIC_REFRESH_PAUSED_MESSAGE)
    if latest is None:
        return
    held = deterministic_failure_hold(latest, mapping)
    if held is not None:
        raise MaterializationRefreshPaused(held)
    if BOUNDED_RECOVERY_OPTION in (latest.execution_options or {}):
        if not _recovery_index_completed(session, latest):
            raise MaterializationRefreshPaused(
                "Automatic materialization is paused until bounded recovery and its "
                "property indexing complete; resume the saved recovery to continue."
            )
    if cancellation_holds_automatic_refresh(latest):
        raise MaterializationRefreshPaused(CANCELLATION_HOLD_MESSAGE)


def cancellation_holds_automatic_refresh(run: TabularOntologyMaterializationRun) -> bool:
    """Whether a cancelled run stops automation from re-running its mapping.

    A run a pipeline requested never holds: a pipeline cancels the runs it owns
    whenever it stops waiting for them, which says nothing about the mapping.
    Pausing the pipeline or the mapping is how a person stops that automation.
    """
    from backend.modules.ontology.projection.policy_runner import PROJECTION_TRIGGER_PIPELINE

    if run.status not in {"cancelled", "failed"} or run.cancel_requested_at is None:
        return False
    return (run.execution_options or {}).get("trigger_kind") != PROJECTION_TRIGGER_PIPELINE


def _recovery_index_completed(session: Any, parent: TabularOntologyMaterializationRun) -> bool:
    from backend.modules.ontology.tabular_mapping.graph_refresh_dependency import (
        GRAPH_REFRESH_OPTION,
    )
    from backend.modules.ontology.tabular_mapping.property_index_coverage import (
        COVERAGE_OPTION,
        compatible_coverage,
    )
    from backend.modules.ontology.tabular_mapping.property_index_work import work_manifest

    if parent.status != "completed":
        return False
    try:
        manifest = work_manifest(parent)
    except ValueError:
        return False
    options = parent.execution_options or {}
    certificate = options.get(COVERAGE_OPTION)
    dependency = options.get(GRAPH_REFRESH_OPTION)
    if not manifest or not isinstance(certificate, dict) or not isinstance(dependency, dict):
        return False
    inputs = manifest.get("coverage_inputs")
    # Verify the saved recovery's work, not a later mapping configuration. Once
    # that work completes, new source/config changes may refresh normally.
    return bool(
        isinstance(inputs, dict)
        and isinstance(inputs.get("fingerprint"), str)
        and inputs.get("source_transaction_id") == str(parent.source_transaction_id)
        and dependency.get("state") == "enqueued"
        and dependency.get("child_run_id") == certificate.get("child_run_id")
        and certificate.get("generation") == manifest["generation"]
        and certificate.get("entity_count") == manifest["entity_count"]
        and compatible_coverage(session, parent, inputs)
    )


STATUS_QUEUED = "queued"
STATUS_CANCELLED = "cancelled"
_CANCELLATION_REASON = (
    "cancelled by operator; any phase-committed row outputs "
    "remain and the next materialization of this mapping reconciles them"
)


def request_run_cancellation(
    session: Any,
    *,
    run: TabularOntologyMaterializationRun,
    reason: str = _CANCELLATION_REASON,
) -> TabularOntologyMaterializationRun:
    """Persist an operator cancellation request.

    Queued work can terminate immediately. Running work observes the request
    at stage boundaries and every 1,000 projected rows, then rolls back its
    graph transaction before recording the terminal cancellation.
    """

    # A claim may have committed since this request loaded a queued row.
    # Serialize with that claim before choosing immediate terminalization.
    session.refresh(run, with_for_update={"key_share": True})
    if run.status not in MATERIALIZATION_RUN_STATUSES.active:
        return run
    now = utcnow()
    run.cancel_requested_at = now
    if run.status == STATUS_QUEUED:
        _terminalize_queued(session, run, reason=reason)
        return run
    session.add(run)
    session.flush()
    return run


def _terminalize_queued(
    session: Any, run: TabularOntologyMaterializationRun, *, reason: str
) -> None:
    now = utcnow()
    run.status = STATUS_CANCELLED
    run.stage = STATUS_CANCELLED
    run.completed_at = now
    run.error = reason
    run.failure_kind = None
    run.lease_token = None
    run.lease_expires_at = None
    session.add(run)
    session.flush()
    close_terminal_materialization_projection(session, run_id=run.id)


def cancel_queued_automatic_runs(
    session: Any,
    *,
    mapping: TabularOntologyMapping,
    reason: str,
) -> list[uuid.UUID]:
    """Cancel the queued runs that automation (not an operator) asked for.

    Used when an operator pauses automatic refresh: a scheduled or sync run
    already waiting would otherwise still take the shared worker's slot. The
    run records no ``cancel_requested_at``, because that stamp is the
    operator-cancellation hold ``require_automatic_refresh_allowed`` reads,
    and resuming must let automatic refresh run again. Manual runs stay
    queued, and a running run finishes its phase-committed work.
    """

    queued = session.exec(
        select(TabularOntologyMaterializationRun).where(
            col(TabularOntologyMaterializationRun.mapping_id) == mapping.id,
            col(TabularOntologyMaterializationRun.project_id) == mapping.project_id,
            col(TabularOntologyMaterializationRun.status).in_(MATERIALIZATION_RUN_STATUSES.queued),
        )
    ).all()
    cancelled: list[uuid.UUID] = []
    for run in queued:
        session.refresh(run, with_for_update={"key_share": True})
        if run.status != STATUS_QUEUED:
            continue
        if (run.execution_options or {}).get("trigger_kind") in (None, "manual"):
            continue
        _terminalize_queued(session, run, reason=reason)
        cancelled.append(run.id)
    return cancelled


def _cancel_for_inactive_mapping(
    session: Any,
    run: TabularOntologyMaterializationRun,
    mapping: TabularOntologyMapping,
) -> str:
    reason = (
        f"cancelled before it started: mapping version {mapping.version} is "
        f"{mapping.status}, so this run would only write outputs the active "
        "mapping replaces"
    )
    request_run_cancellation(session, run=run, reason=reason)
    logger.info(
        "materialization run %s cancelled: mapping %s is %s", run.id, mapping.id, mapping.status
    )
    return reason


def cancel_queued_runs_of_inactive_mapping(
    session: Any,
    *,
    mapping: TabularOntologyMapping,
) -> None:
    """Cancel the waiting runs of a mapping that just stopped being active.

    Call this after staging the superseded or retired status. Such a mapping
    never materializes again, yet a run queued before the change would still
    take the shared worker's single slot and write outputs the newer version
    (or the retirement) discards. Only queued runs are cancelled: a running one
    finishes its phase-committed work, and the active version's cleanup
    reconciles predecessor outputs either way.

    Runs name the physical mapping row. A Main mapping retired or superseded
    inside a branch changes a working copy with its own id, so Main's runs keep
    going: Main still materializes it until the branch merges.
    """

    queued = session.exec(
        select(TabularOntologyMaterializationRun)
        .where(
            col(TabularOntologyMaterializationRun.mapping_id) == mapping.id,
            col(TabularOntologyMaterializationRun.project_id) == mapping.project_id,
            col(TabularOntologyMaterializationRun.status).in_(MATERIALIZATION_RUN_STATUSES.queued),
        )
        .execution_options(include_all_project_branches=True)
    ).all()
    for run in queued:
        with selected_branch_scope(run.project_branch_id):
            _cancel_for_inactive_mapping(session, run, mapping)


def cancel_delivered_run_of_inactive_mapping(
    session: Any,
    run: TabularOntologyMaterializationRun,
) -> Refused | None:
    """Finish a delivered queued run as cancelled when its mapping is inactive.

    The approval, retirement and source-health paths cancel queued runs as the
    status changes. This is the backstop at claim time for every other way a
    mapping stops being active (a branch merge promoting a supersede, a status
    change racing an enqueue), so a stale broker message never spends the slot.
    """

    if run.status not in MATERIALIZATION_RUN_STATUSES.queued:
        return None
    mapping = session.get(TabularOntologyMapping, run.mapping_id)
    if mapping is None or mapping.status == "active":
        return None
    reason = _cancel_for_inactive_mapping(session, run, mapping)
    delivery_outcome.record_refused()
    return Refused(run_id=run.id, reason=reason)


def cancel_run(
    session_factory: Callable[[], Any],
    *,
    run_id: uuid.UUID,
    lease_token: uuid.UUID,
) -> None:
    """Record cooperative cancellation after the current transaction rolls back.

    What rolls back is the CURRENT phase, not necessarily the whole run: the
    queued worker commits at the projector's phase boundaries (see
    ``phase_checkpoint`` in ``backend.workers.tabular_materialization``), so a
    cancel that lands after a phase commit keeps that phase's row outputs.
    """

    try:
        with session_factory() as side:
            cancel_run_fenced(
                side,
                MATERIALIZATION_RUN_KIND,
                run_id,
                lease_token=lease_token,
                status=STATUS_CANCELLED,
                values={
                    "stage": STATUS_CANCELLED,
                    "error": _CANCELLATION_REASON,
                },
            )
            close_terminal_materialization_projection(side, run_id=run_id)
            side.commit()
    except RunLeaseLost:
        logger.warning("materialization %s: not recording cancellation, the lease moved on", run_id)
    except Exception:  # noqa: BLE001
        logger.exception("materialization %s: could not record cancellation", run_id)


__all__ = [
    "AUTOMATIC_REFRESH_PAUSED_MESSAGE",
    "cancel_delivered_run_of_inactive_mapping",
    "cancel_queued_automatic_runs",
    "cancel_queued_runs_of_inactive_mapping",
    "cancel_run",
    "lock_mapping_admission",
    "request_run_cancellation",
]
