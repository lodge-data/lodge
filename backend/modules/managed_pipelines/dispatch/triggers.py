"""Managed-pipeline trigger dispatch contract."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any, Optional

from sqlalchemy import or_
from sqlmodel import Session, col, select

from backend.core.ontology.branch_visibility import main_owned_clause
from backend.models.assets.materializations import AssetMaterialization
from backend.models.connectors.ingestion_jobs import IngestionJob
from backend.models.pipelines import (
    ManagedPipelineDefinition,
    ManagedPipelineTrigger,
    ManagedPipelineTriggerType,
)
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.dispatch.contracts import (
    FINGERPRINT_KEY_COMPLETED_CONNECTOR_ID,
    FINGERPRINT_KEY_COMPLETED_INGESTION_JOB_ID,
    ManagedPipelineDispatchSummary,
)
from backend.modules.managed_pipelines.dispatch.queue import queue_pipeline_advance
from backend.modules.managed_pipelines.dispatch.trigger_helpers import (
    _acquire_stream_definition_dispatch_lock,
    _as_utc,
    _has_open_stream_run_for_definition,
    _has_recent_stream_run_for_definition,
    _latest_trigger_materialization,
    _next_fire_at,
    _release_stream_definition_dispatch_lock,
    _schedule_label_matches_no_step,
    _stream_connector_has_open_sync,
    _stream_definition_has_open_connector_sync,
    _trigger_start_node_keys,
    _trigger_target_node_keys,
    _utcnow,
)
from backend.modules.managed_pipelines.service import ManagedPipelineConflictError

logger = logging.getLogger(__name__)
StartPipelineRun = Callable[..., Any]
STREAM_BACKPRESSURE_RETRY_SECONDS = 60


def dispatch_due_pipeline_triggers(
    session: Session,
    *,
    start_pipeline_run_fn: StartPipelineRun,
    now: Optional[datetime] = None,
    limit: int = 100,
) -> ManagedPipelineDispatchSummary:
    now = _as_utc(now or _utcnow())
    candidates = list(
        session.exec(
            select(ManagedPipelineTrigger)
            .join(
                ManagedPipelineDefinition,
                col(ManagedPipelineDefinition.id) == col(ManagedPipelineTrigger.definition_id),
            )
            .where(ManagedPipelineDefinition.triggers_enabled == True)  # noqa: E712
            .where(col(ManagedPipelineDefinition.archived_at).is_(None))
            .where(main_owned_clause(ManagedPipelineDefinition))
            .where(ManagedPipelineTrigger.enabled == True)  # noqa: E712
            .where(
                col(ManagedPipelineTrigger.trigger_type).in_(
                    [
                        ManagedPipelineTriggerType.INTERVAL.value,
                        ManagedPipelineTriggerType.CRON.value,
                        ManagedPipelineTriggerType.STREAM.value,
                        ManagedPipelineTriggerType.UPSTREAM_MATERIALIZATION.value,
                    ]
                )
            )
            .where(
                or_(
                    col(ManagedPipelineTrigger.next_fire_at).is_(None),
                    col(ManagedPipelineTrigger.next_fire_at) <= now,
                    col(ManagedPipelineTrigger.trigger_type)
                    == ManagedPipelineTriggerType.UPSTREAM_MATERIALIZATION.value,
                )
            )
            .order_by(col(ManagedPipelineTrigger.next_fire_at), col(ManagedPipelineTrigger.id))
            .limit(limit)
            .with_for_update(skip_locked=True, of=ManagedPipelineTrigger)
        ).all()
    )
    due: list[tuple[ManagedPipelineTrigger, AssetMaterialization | None]] = []
    from backend.modules.managed_pipelines.connector_pipelines.dispatch import (
        Readiness,
        connector_pipeline_readiness,
    )

    for trigger in candidates:
        if trigger.trigger_type == ManagedPipelineTriggerType.UPSTREAM_MATERIALIZATION.value:
            materialization = _latest_trigger_materialization(session, trigger, now=now)
            if materialization is not None:
                due.append((trigger, materialization))
            continue
        if (
            trigger.trigger_type == ManagedPipelineTriggerType.STREAM.value
            and _has_open_stream_run_for_definition(session, trigger)
        ):
            continue
        if trigger.trigger_type == ManagedPipelineTriggerType.STREAM.value:
            recent_stream_run = _has_recent_stream_run_for_definition(session, trigger, now)
            if recent_stream_run:
                continue
        if (
            trigger.trigger_type == ManagedPipelineTriggerType.STREAM.value
            and _stream_connector_has_open_sync(session, trigger)
        ):
            continue
        if trigger.next_fire_at is None or _as_utc(trigger.next_fire_at) <= now:
            due.append((trigger, None))

    dispatched = 0
    failed = 0
    for trigger, materialization in due:
        if _schedule_label_matches_no_step(session, trigger):
            logger.warning(
                "Holding schedule %s: it names connection %s, which no step of pipeline %s syncs",
                trigger.id,
                (trigger.config or {}).get("connector_id"),
                trigger.definition_id,
            )
            trigger.next_fire_at = _next_fire_at(trigger, now)
            session.add(trigger)
            continue
        readiness = connector_pipeline_readiness(session, trigger)
        if readiness is Readiness.HELD:
            # Retrying every tick cannot fix it, and a schedule stuck in the past
            # sorts ahead of every healthy one. Move it to its next slot.
            logger.warning(
                "Holding schedule %s: pipeline %s syncs a connection that is missing, "
                "disconnected or needs attention",
                trigger.id,
                trigger.definition_id,
            )
            trigger.next_fire_at = _next_fire_at(trigger, now)
            session.add(trigger)
            continue
        if readiness is Readiness.WAIT:
            continue
        if _postponed_for_connector_backoff(session, trigger, now):
            continue
        if (
            trigger.trigger_type == ManagedPipelineTriggerType.STREAM.value
            and _has_open_stream_run_for_definition(session, trigger)
        ):
            continue
        if trigger.trigger_type == ManagedPipelineTriggerType.STREAM.value:
            recent_stream_run = _has_recent_stream_run_for_definition(session, trigger, now)
            if recent_stream_run:
                continue
        if (
            trigger.trigger_type == ManagedPipelineTriggerType.STREAM.value
            and _stream_definition_has_open_connector_sync(session, trigger)
        ):
            continue
        definition = session.get(ManagedPipelineDefinition, trigger.definition_id)
        project = session.get(Project, trigger.project_id)
        if definition is None or project is None:
            continue
        if materialization is not None:
            due_at = _as_utc(materialization.emitted_at)
            run_key = f"upstream-materialization:{trigger.id}:{materialization.id}"
            input_fingerprints = {
                "asset_kind": materialization.asset_kind,
                "asset_id": str(materialization.asset_id),
                "asset_materialization_id": str(materialization.id),
                "asset_materialized_at": materialization.emitted_at.isoformat(),
            }
        elif trigger.trigger_type == ManagedPipelineTriggerType.STREAM.value:
            due_at = trigger.next_fire_at or now
            run_key = f"stream:{trigger.id}:{due_at.isoformat()}"
            input_fingerprints = {
                "trigger_due_at": due_at.isoformat(),
                "stream_connector_id": str((trigger.config or {}).get("connector_id") or ""),
            }
        else:
            due_at = trigger.next_fire_at or now
            run_key = f"scheduled:{trigger.id}:{due_at.isoformat()}"
            input_fingerprints = {"trigger_due_at": due_at.isoformat()}
        stream_lock_acquired = False
        if trigger.trigger_type == ManagedPipelineTriggerType.STREAM.value:
            stream_lock_acquired = _acquire_stream_definition_dispatch_lock(definition.id)
            if not stream_lock_acquired:
                continue
        try:
            run = start_pipeline_run_fn(
                session,
                project=project,
                definition_id=definition.id,
                trigger_id=trigger.id,
                trigger_reason=trigger.trigger_type,
                advance_immediately=False,
                service_identity=(
                    "stream_scheduler"
                    if trigger.trigger_type == ManagedPipelineTriggerType.STREAM.value
                    else "scheduler"
                ),
                run_key=run_key,
                input_fingerprints=input_fingerprints,
                target_node_keys=_trigger_target_node_keys(trigger),
                start_node_keys=_trigger_start_node_keys(session, trigger),
                include_downstream=True,
                now=now,
            )
            queue_pipeline_advance(session, run)
            trigger.last_fire_at = due_at
            trigger.next_fire_at = _next_fire_at(trigger, now)
            session.add(trigger)
            dispatched += 1
        except ManagedPipelineConflictError as exc:
            if stream_lock_acquired:
                _release_stream_definition_dispatch_lock(definition.id)
            if trigger.trigger_type == ManagedPipelineTriggerType.STREAM.value:
                trigger.next_fire_at = now + timedelta(seconds=STREAM_BACKPRESSURE_RETRY_SECONDS)
                session.add(trigger)
            logger.info(
                "managed pipeline trigger %s dispatch skipped: %s",
                trigger.id,
                exc,
            )
        except Exception:
            if stream_lock_acquired:
                _release_stream_definition_dispatch_lock(definition.id)
            failed += 1
            logger.exception("managed pipeline trigger %s dispatch failed", trigger.id)
    return ManagedPipelineDispatchSummary(
        advanced_runs=0,
        dispatched_runs=dispatched,
        failed_runs=failed,
        triggers_scanned=len(candidates),
        triggers_due=len(due),
    )


def _postponed_for_connector_backoff(
    session: Session, trigger: ManagedPipelineTrigger, now: datetime
) -> bool:
    """Push a schedule past its failing connections' backoff instead of starting now."""
    if trigger.trigger_type not in {
        ManagedPipelineTriggerType.INTERVAL.value,
        ManagedPipelineTriggerType.CRON.value,
    }:
        return False
    from backend.modules.managed_pipelines.connector_pipelines.backoff import (
        trigger_backoff_until,
    )

    following = _next_fire_at(trigger, now)
    base = max((following - now) if following else timedelta(), timedelta(minutes=5))
    until = trigger_backoff_until(session, trigger, base=base, now=now)
    if until is None:
        return False
    trigger.next_fire_at = until
    session.add(trigger)
    return True


def dispatch_pipeline_triggers_for_connector_completion(
    session: Session,
    *,
    start_pipeline_run_fn: StartPipelineRun,
    connector_id: uuid.UUID,
    job_id: uuid.UUID,
    now: Optional[datetime] = None,
    limit: int = 100,
) -> ManagedPipelineDispatchSummary:
    now = now or _utcnow()
    triggers = list(
        session.exec(
            select(ManagedPipelineTrigger)
            .join(
                ManagedPipelineDefinition,
                col(ManagedPipelineDefinition.id) == col(ManagedPipelineTrigger.definition_id),
            )
            .where(ManagedPipelineDefinition.triggers_enabled == True)  # noqa: E712
            .where(col(ManagedPipelineDefinition.archived_at).is_(None))
            .where(main_owned_clause(ManagedPipelineDefinition))
            .where(ManagedPipelineTrigger.enabled == True)  # noqa: E712
            .where(
                col(ManagedPipelineTrigger.trigger_type).in_(
                    [
                        ManagedPipelineTriggerType.CONNECTOR_COMPLETION.value,
                        ManagedPipelineTriggerType.STREAM.value,
                    ]
                )
            )
            .where(ManagedPipelineTrigger.config["connector_id"].as_string() == str(connector_id))
            .order_by(col(ManagedPipelineTrigger.id))
            .limit(limit)
        ).all()
    )
    job = session.get(IngestionJob, job_id)
    context = (job.result_details or {}).get("dispatch_context") if job else None
    parent_run_id = context.get("pipeline_run_id") if isinstance(context, dict) else None
    from backend.models.pipelines import ManagedPipelineRun

    parent_run = (
        session.get(ManagedPipelineRun, uuid.UUID(parent_run_id)) if parent_run_id else None
    )
    dispatched = 0
    failed = 0
    for trigger in triggers:
        if parent_run is not None and trigger.definition_id == parent_run.definition_id:
            continue
        definition = session.get(ManagedPipelineDefinition, trigger.definition_id)
        project = session.get(Project, trigger.project_id)
        if definition is None or project is None:
            continue
        if (
            trigger.trigger_type == ManagedPipelineTriggerType.STREAM.value
            and _has_open_stream_run_for_definition(session, trigger)
        ):
            continue
        if (
            trigger.trigger_type == ManagedPipelineTriggerType.STREAM.value
            and _has_recent_stream_run_for_definition(session, trigger, now)
        ):
            continue
        if (
            trigger.trigger_type == ManagedPipelineTriggerType.STREAM.value
            and _stream_definition_has_open_connector_sync(
                session,
                trigger,
                except_connector_id=connector_id,
            )
        ):
            continue
        trigger_reason = (
            ManagedPipelineTriggerType.STREAM.value
            if trigger.trigger_type == ManagedPipelineTriggerType.STREAM.value
            else ManagedPipelineTriggerType.CONNECTOR_COMPLETION.value
        )
        run_key = (
            f"stream:{trigger.id}:after:{job_id}"
            if trigger.trigger_type == ManagedPipelineTriggerType.STREAM.value
            else f"connector-completion:{trigger.id}:{job_id}"
        )
        input_fingerprints = (
            {
                FINGERPRINT_KEY_COMPLETED_CONNECTOR_ID: str(connector_id),
                FINGERPRINT_KEY_COMPLETED_INGESTION_JOB_ID: str(job_id),
                "stream_connector_id": str(connector_id),
                "previous_ingestion_job_id": str(job_id),
                "triggered_at": now.isoformat(),
            }
            if trigger.trigger_type == ManagedPipelineTriggerType.STREAM.value
            else {
                FINGERPRINT_KEY_COMPLETED_CONNECTOR_ID: str(connector_id),
                FINGERPRINT_KEY_COMPLETED_INGESTION_JOB_ID: str(job_id),
                "triggered_at": now.isoformat(),
            }
        )
        service_identity = (
            "connector_stream"
            if trigger.trigger_type == ManagedPipelineTriggerType.STREAM.value
            else "connector_sync"
        )
        stream_lock_acquired = False
        if trigger.trigger_type == ManagedPipelineTriggerType.STREAM.value:
            stream_lock_acquired = _acquire_stream_definition_dispatch_lock(definition.id)
            if not stream_lock_acquired:
                continue
        try:
            run = start_pipeline_run_fn(
                session,
                project=project,
                definition_id=definition.id,
                trigger_id=trigger.id,
                trigger_reason=trigger_reason,
                advance_immediately=False,
                service_identity=service_identity,
                run_key=run_key,
                input_fingerprints=input_fingerprints,
                target_node_keys=_trigger_target_node_keys(trigger),
                start_node_keys=_trigger_start_node_keys(session, trigger),
                include_downstream=True,
                now=now,
            )
            queue_pipeline_advance(session, run)
            trigger.last_fire_at = now
            if trigger.trigger_type == ManagedPipelineTriggerType.STREAM.value:
                trigger.next_fire_at = _next_fire_at(trigger, now)
            session.add(trigger)
            dispatched += 1
        except ManagedPipelineConflictError as exc:
            if stream_lock_acquired:
                _release_stream_definition_dispatch_lock(definition.id)
            if trigger.trigger_type == ManagedPipelineTriggerType.STREAM.value:
                trigger.next_fire_at = now + timedelta(seconds=STREAM_BACKPRESSURE_RETRY_SECONDS)
                session.add(trigger)
            logger.info(
                "managed pipeline trigger %s dispatch skipped: %s",
                trigger.id,
                exc,
            )
        except Exception:
            if stream_lock_acquired:
                _release_stream_definition_dispatch_lock(definition.id)
            failed += 1
            logger.exception(
                "managed pipeline connector-completion trigger %s dispatch failed",
                trigger.id,
            )
    return ManagedPipelineDispatchSummary(
        advanced_runs=0,
        dispatched_runs=dispatched,
        failed_runs=failed,
        triggers_scanned=len(triggers),
        triggers_due=len(triggers),
    )
