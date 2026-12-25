"""Dramatiq actors for managed-pipeline execution."""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Any, cast

import dramatiq
from dramatiq.middleware import Interrupt, Shutdown
from dramatiq.middleware.time_limit import TimeLimitExceeded
from sqlmodel import Session, select

import backend.modules.managed_pipelines.runs.handoff as _handoff
import backend.modules.managed_pipelines.runs.state as _run_state
import backend.workers.runtime as _runtime
from backend.core.db.lock_contention import is_lock_contention
from backend.core.jobs.cancel_flag import set_run_cancel_flag
from backend.core.ontology.branch_visibility import is_main_owned
from backend.core.ops.drain_lease import hold_drain_lease
from backend.core.public_errors import INTERNAL, TOO_SLOW, advice_for_kind, public_error_text
from backend.models.pipelines.definitions import ManagedPipelineTrigger
from backend.models.pipelines.enums import ManagedPipelineRunStatus, ManagedPipelineTriggerType
from backend.models.pipelines.runs import ManagedPipelineRun, ManagedPipelineRunNode
from backend.modules.managed_pipelines.runs.webhook_claims import release_run_events
from backend.modules.metering.pipeline_run_attribution import PIPELINE_RUN_KEY
from backend.workers.pipeline_offers import OFFER_OPTION, record_offer

logger = logging.getLogger(__name__)


def _refresh_settings() -> None:
    """Apply DB-stored setting overrides (e.g. the configured agent model and
    its provider API keys) to this worker process before running a pipeline.

    Without this the worker's ``settings`` lacks the admin-panel-configured
    provider credentials, so ``get_active_agent`` judges the chosen model
    unavailable and silently falls back to a different provider (e.g. the local
    ChatGPT Codex login) than the one the operator selected.
    """
    _runtime.refresh_settings_overrides()


@dramatiq.actor(
    queue_name="managed_pipelines",
    max_retries=0,
    time_limit=3_600_000,  # 1 hour
    # A deploy's SIGTERM raises Shutdown here, and the advance hands its run
    # back with every finished step kept (runs/handoff.py).
    notify_shutdown=True,
)
def advance_managed_pipeline_run(
    run_id: str,
    actor_id: str | None = None,
    project_branch_id: str | None = None,
) -> None:
    """Advance a managed-pipeline run in the worker process."""

    from backend.core.project_branches.runtime import resolve_project_branch_argument

    # Reported per argument. Folding all three into one message that names
    # only run_id sent readers chasing a run id that was never the problem --
    # the usual culprit is the branch route, which is rejected when it
    # disagrees with the broker-stamped scope rather than when it is malformed.
    try:
        parsed_run_id = uuid.UUID(run_id)
    except (TypeError, ValueError):
        logger.warning("Managed pipeline advance rejected: run_id=%r is not a UUID", run_id)
        return
    try:
        parsed_actor_id = uuid.UUID(actor_id) if actor_id else None
    except (TypeError, ValueError):
        logger.warning(
            "Managed pipeline advance rejected for run %s: actor_id=%r is not a UUID",
            parsed_run_id,
            actor_id,
        )
        return
    try:
        parsed_project_branch_id = resolve_project_branch_argument(project_branch_id)
    except ValueError as exc:
        logger.warning(
            "Managed pipeline advance rejected for run %s: project_branch_id=%r %s. "
            "The queue message carries the branch it was enqueued under, so send "
            "this message from inside that branch's scope rather than passing the "
            "id alone.",
            parsed_run_id,
            project_branch_id,
            exc,
        )
        return

    from backend.core.ontology.branch_scope import selected_branch_scope

    with selected_branch_scope(parsed_project_branch_id):
        if _skip_obsolete_run(parsed_run_id):
            return

        with (
            hold_drain_lease("managed-pipeline", label=f"run={parsed_run_id}", resumable=True),
            _handoff.advancing(parsed_run_id),
        ):
            _refresh_settings()

            try:
                # Match connector-completion worker bootstrap before importing
                # managed-pipeline execution. These imports populate asset/sensor
                # registries used at finalization.
                import backend.modules.asset_graph.assets  # noqa: F401
                import backend.modules.asset_graph.sensors.concrete  # noqa: F401
                from backend.models.projects.projects import Project
                from backend.modules.managed_pipelines.runs.execution import (
                    advance_pipeline_run,
                )
                from backend.workers.pipeline_session import pipeline_execution_session

                with pipeline_execution_session(parsed_run_id) as session:
                    if session is None:
                        return
                    _handoff.bound_advance_statements(session)
                    run = session.get(ManagedPipelineRun, parsed_run_id)
                    if run is None:
                        logger.info(
                            "Managed pipeline run %s no longer exists",
                            parsed_run_id,
                        )
                        return
                    if _stop_closed_branch_run(session, run, lock=True):
                        return
                    project = session.get(Project, run.project_id)
                    if project is None:
                        logger.warning(
                            "Managed pipeline run %s references missing project %s",
                            parsed_run_id,
                            run.project_id,
                        )
                        return
                    from backend.modules.managed_pipelines.runs.stream_idle import is_asleep

                    try:
                        advanced = advance_pipeline_run(
                            session,
                            project=project,
                            run_id=run.id,
                            actor_id=parsed_actor_id,
                        )
                        went_to_sleep = is_asleep(advanced)
                        session.commit()
                    except Exception as exc:
                        from backend.modules.managed_pipelines.runs.execution_fence import (
                            recover_contended_transform_nodes,
                        )

                        try:
                            recover_contended_transform_nodes(session, parsed_run_id, exc)
                        except Exception:
                            logger.exception(
                                "Could not preserve contended transform retry for run %s",
                                parsed_run_id,
                            )
                        raise
                    from backend.modules.asset_graph.dispatch.retry import (
                        dispatch_post_commit_materializations,
                    )

                    dispatch_post_commit_materializations(session)
                    if went_to_sleep:
                        _recheck_sleeping_run(session, parsed_run_id)
            except Shutdown:
                logger.warning(
                    "Managed pipeline run %s interrupted by worker shutdown; handing it back",
                    parsed_run_id,
                )
                _hand_back_after_shutdown(
                    parsed_run_id,
                    actor_id=parsed_actor_id,
                    project_branch_id=parsed_project_branch_id,
                )
                raise
            except Interrupt as exc:
                # ``TimeLimitExceeded`` and ``Shutdown`` subclass
                # ``Interrupt``, which subclasses BaseException, so the
                # ``except Exception`` below never saw them: an advance killed
                # by the actor time limit or by a deploy restart left the run
                # and every open node in ``running`` with no error at all,
                # nudged every 60 seconds for the rest of its life. Recorded
                # with the reason, then re-raised so dramatiq's own handling
                # is unchanged.
                logger.warning(
                    "Managed pipeline run %s interrupted during worker advance: %s",
                    parsed_run_id,
                    type(exc).__name__,
                )
                with _runtime.get_session() as session:
                    _mark_run_failed_after_worker_exception(
                        session,
                        run_id=parsed_run_id,
                        exc=exc,
                    )
                    session.commit()
                raise
            except _handoff.AdvanceYielded:
                # Every step before the checkpoint is committed. Another
                # advance holds the workflow; finish this one after it.
                _retry_contended_advance(parsed_run_id, actor_id=parsed_actor_id)
                return
            except Exception as exc:
                if is_lock_contention(exc):
                    # Another writer held a lock this advance needed. Its work
                    # rolled back whole, table cursors included, so the run is
                    # where it was; advancing again later finishes it. Failing
                    # the run here is what stopped live pipelines.
                    logger.warning(
                        "Managed pipeline run %s advance hit lock contention; retrying: %s",
                        parsed_run_id,
                        exc,
                    )
                    _retry_contended_advance(parsed_run_id, actor_id=parsed_actor_id)
                    return
                if _lost_to_access_refresh(parsed_run_id, exc):
                    # The advance rolled back whole and can record nothing until
                    # it can see its steps again.
                    logger.warning(
                        "Managed pipeline run %s lost sight of its own steps; "
                        "advancing again after project access updates: %s",
                        parsed_run_id,
                        exc,
                    )
                    _handoff.mark_access_refresh_handoff(parsed_run_id)
                    _retry_contended_advance(parsed_run_id, actor_id=parsed_actor_id)
                    return
                logger.exception(
                    "Managed pipeline run %s failed during worker advance",
                    parsed_run_id,
                )
                with _runtime.get_session() as session:
                    _mark_run_failed_after_worker_exception(
                        session,
                        run_id=parsed_run_id,
                        exc=exc,
                    )
                    session.commit()


def _hand_back_after_shutdown(
    run_id: uuid.UUID,
    *,
    actor_id: uuid.UUID | None,
    project_branch_id: uuid.UUID | None,
) -> None:
    """Requeue the interrupted step and offer the advance to the next worker.

    Never raises: the worker is stopping, and the shutdown marker plus the
    scheduler's nudge of active runs remain the recovery path.
    """

    from backend.workers.pipeline_session import pipeline_execution_session

    try:
        with pipeline_execution_session(run_id) as session:
            if session is None:
                # Another executor already holds the run, or its actor can no
                # longer run it; whoever advances next recovers it.
                return
            run = _handoff.hand_back_after_shutdown(session, run_id)
            if run is None:
                return
            tenant_id = run.tenant_id
            session.commit()
        _handoff.clear_handoff_marker(run_id)
        enqueue_managed_pipeline_advance(
            run_id=run_id,
            tenant_id=tenant_id,
            actor_id=actor_id,
            project_branch_id=project_branch_id,
        )
        logger.info("Managed pipeline run %s handed back to the queue at shutdown", run_id)
    except Exception:  # noqa: BLE001 - must not mask the worker's shutdown
        logger.exception("Managed pipeline run %s shutdown handoff failed", run_id)


def _recheck_sleeping_run(session: Session, run_id: uuid.UUID) -> None:
    """Wake a live run this advance put to sleep if its input arrived meanwhile.

    A failure is logged, not raised: the advance itself already committed, and
    a sleeping run also rechecks its source on its own.
    """

    from backend.modules.managed_pipelines.runs.stream_idle import wake_if_input_arrived

    try:
        wake_if_input_arrived(session, run_id)
    except Exception:
        session.rollback()
        logger.exception("Managed pipeline run %s could not recheck its sleeping source", run_id)


def enqueue_managed_pipeline_advance(
    *,
    run_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID | None = None,
    project_branch_id: uuid.UUID | None = None,
    delay_seconds: int = 0,
) -> None:
    """Queue a managed-pipeline advance message."""

    if project_branch_id is None:
        from backend.core.ontology.branch_scope import current_project_branch_id

        project_branch_id = current_project_branch_id()
    args = (
        str(run_id),
        str(actor_id) if actor_id is not None else None,
        str(project_branch_id) if project_branch_id is not None else None,
    )
    options: dict[str, Any] = {"args": args}
    # The persisted run owns this scope, including an explicitly tenantless
    # run. An administrator's ambient context is not its worker identity.
    options["tenant_id"] = str(tenant_id) if tenant_id is not None else None
    # The advance meters against its own run, never the run that enqueued it.
    options[PIPELINE_RUN_KEY] = str(run_id)
    if delay_seconds > 0:
        options["delay"] = delay_seconds * 1000
    # Recorded before the send, so a delivery that runs at once still clears it.
    options[OFFER_OPTION] = record_offer(run_id)
    advance_managed_pipeline_run.send_with_options(**options)


def _lost_to_access_refresh(run_id: uuid.UUID, exc: BaseException) -> bool:
    """Whether the advance failed because a refresh hid the run's own steps.

    Steps are read through their workflow, which a record hold hides while the
    workflow is classified. A vanished row with no refresh
    behind it is a real failure and is recorded as one.
    """

    from sqlalchemy.orm.exc import ObjectDeletedError, StaleDataError

    from backend.core.db.lock_contention import error_chain
    from backend.modules.assets import AssetKind
    from backend.modules.permissions.data_access.record_holds import (
        asset_held,
    )

    if not any(isinstance(e, (ObjectDeletedError, StaleDataError)) for e in error_chain(exc)):
        return False
    with _runtime.get_session() as session:
        run = session.get(ManagedPipelineRun, run_id)
        return run is not None and asset_held(
            session, AssetKind.WORKFLOW_AUTOMATION, [run.definition_id]
        )


def _retry_contended_advance(run_id: uuid.UUID, *, actor_id: uuid.UUID | None) -> None:
    from backend.modules.managed_pipelines.runs.streaming import (
        CONTENDED_RETRY_SECONDS,
        enqueue_next_advance,
    )

    with _runtime.get_session() as session:
        run = session.get(ManagedPipelineRun, run_id)
        if run is not None and run.status not in _run_state.TERMINAL_RUN_STATUSES:
            enqueue_next_advance(run, actor_id, delay_seconds=CONTENDED_RETRY_SECONDS)


def _stop_closed_branch_run(
    session: Session, run: ManagedPipelineRun, *, lock: bool = False
) -> bool:
    from backend.core.ontology.branch_write_fence import settles_branch_runs
    from backend.core.project_branches.runtime import project_branch_is_active

    if is_main_owned(run, session) or project_branch_is_active(
        session, cast(uuid.UUID, run.project_branch_id), lock=lock
    ):
        return False
    with settles_branch_runs(session):
        _mark_run_failed_after_worker_exception(
            session, run_id=run.id, exc=RuntimeError("project branch is no longer active")
        )
        session.commit()
    return True


def _skip_obsolete_run(run_id: uuid.UUID) -> bool:
    """Return true when a queued advance message no longer has useful work.

    Delayed live-window messages can survive an operator pause. Keep this check
    tiny and ahead of settings refresh / registry imports so stale messages are
    cheap for the worker to discard.
    """

    with _runtime.get_session() as session:
        run = session.get(ManagedPipelineRun, run_id)
        if run is None:
            logger.info("Managed pipeline run %s no longer exists", run_id)
            return True
        if run.status in _run_state.TERMINAL_RUN_STATUSES:
            return True
        if _stop_closed_branch_run(session, run):
            return True
        if (
            run.trigger_reason == ManagedPipelineTriggerType.STREAM.value
            and run.trigger_id is not None
        ):
            trigger = session.get(ManagedPipelineTrigger, run.trigger_id)
            if trigger is not None and not trigger.enabled:
                set_run_cancel_flag(run.id)
                now = datetime.now(timezone.utc)
                nodes = session.exec(
                    select(ManagedPipelineRunNode).where(ManagedPipelineRunNode.run_id == run.id)
                ).all()
                from backend.modules.managed_pipelines.ontology.readiness import (
                    cancel_owned_requests,
                )

                cancel_owned_requests(
                    session,
                    run=run,
                    assets=[
                        *(run.output_assets or []),
                        *(asset for node in nodes for asset in node.output_assets or []),
                    ],
                )
                for node in nodes:
                    if node.status not in _run_state.OPEN_RUN_NODE_STATUSES:
                        continue
                    node.status = ManagedPipelineRunStatus.CANCELLED.value
                    node.started_at = node.started_at or now
                    node.completed_at = now
                    node.skipped_reason = "operator cancelled the pipeline run"
                    session.add(node)
                run.status = ManagedPipelineRunStatus.CANCELLED.value
                run.started_at = run.started_at or now
                run.completed_at = now
                run.terminal_error_summary = (
                    run.terminal_error_summary or "live stream paused by operator"
                )
                session.add(run)
                release_run_events(session, run.id)
                session.commit()
                logger.info(
                    "Skipped disabled live stream run %s for trigger %s",
                    run.id,
                    trigger.id,
                )
                return True
    return False


def _worker_failure_message(exc: BaseException) -> str:
    """The run's stored failure in plain words; the class name stays in the step's kind."""
    if isinstance(exc, TimeLimitExceeded):
        return TOO_SLOW
    detail = str(exc).strip()
    if not detail:
        return advice_for_kind(type(exc).__name__) or INTERNAL
    return f"The pipeline stopped: {public_error_text(detail)}"


def _mark_run_failed_after_worker_exception(
    session: Session,
    *,
    run_id: uuid.UUID,
    exc: BaseException,
) -> None:
    run = session.get(ManagedPipelineRun, run_id)
    if run is None or run.status in _run_state.TERMINAL_RUN_STATUSES:
        return
    now = datetime.now(timezone.utc)
    message = _worker_failure_message(exc)
    nodes = session.exec(
        select(ManagedPipelineRunNode).where(ManagedPipelineRunNode.run_id == run_id)
    ).all()
    from backend.modules.managed_pipelines.ontology.readiness import cancel_owned_requests

    cancel_owned_requests(
        session,
        run=run,
        assets=[
            *(run.output_assets or []),
            *(asset for node in nodes for asset in node.output_assets or []),
        ],
    )
    for node in nodes:
        if node.status not in _run_state.OPEN_RUN_NODE_STATUSES:
            continue
        _run_state.mark_node_failed(
            node,
            now=now,
            message=message,
            exc=exc,
            kind=type(exc).__name__,
            where=f"node_key={node.node_key}",
        )
        session.add(node)
    run.status = "failed"
    if run.started_at is None:
        run.started_at = now
    run.completed_at = now
    run.terminal_error_summary = _run_state.redacted_message(message)
    session.add(run)
    release_run_events(session, run.id)


__all__ = [
    "advance_managed_pipeline_run",
    "enqueue_managed_pipeline_advance",
]
