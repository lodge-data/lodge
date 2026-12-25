"""Live managed-pipeline run controls."""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timezone
from typing import Any, AsyncIterator, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse
from sqlmodel import col, select

from backend.api.auth.tenant_capabilities import (
    require_project_confined_tenant_capability,
    require_tenant_capability,
)
from backend.api.deps import get_session, parse_actor
from backend.api.managed_pipelines.contracts import (
    _RUN_STREAM_HEARTBEAT_INTERVAL_SECONDS,
    _RUN_STREAM_MAX_DURATION_SECONDS,
    _RUN_STREAM_POLL_INTERVAL_SECONDS,
    _RUN_TERMINAL_STATUSES,
)
from backend.api.managed_pipelines.helpers import (
    _load_definition_project,
    _load_run_project,
    _run_read,
    _to_http_error,
)
from backend.api.response_docs import OpenResponse
from backend.core.auth.base import AuthUser
from backend.core.io.sse import format_sse
from backend.core.jobs.cancel_flag import (
    clear_run_cancel_flag,
    is_run_cancel_requested,
    set_run_cancel_flag,
)
from backend.models.pipelines.definitions import ManagedPipelineTrigger
from backend.models.pipelines.enums import ManagedPipelineRunStatus, ManagedPipelineTriggerType
from backend.models.pipelines.runs import ManagedPipelineRun
from backend.models.pipelines.schemas import ManagedPipelineRunRead
from backend.modules.managed_pipelines import (
    ManagedPipelineConflictError,
    ManagedPipelineNotFoundError,
    ManagedPipelineValidationError,
    run_nodes_for_run,
    start_or_reuse_stream_run,
)
from backend.modules.managed_pipelines.runs.start import OPEN_STREAM_RUN_STATUSES
from backend.modules.managed_pipelines.runs.webhook_claims import release_run_events
from backend.modules.managed_pipelines.runtime.connector import cancel_pending_and_running
from backend.workers.managed_pipelines import enqueue_managed_pipeline_advance

router = APIRouter()


def _run_snapshot_payload(session, run: ManagedPipelineRun) -> dict[str, Any]:
    """Shape the SSE payload from a fresh DB read of the run + its nodes.

    Mirrors ``backend/api/jobs.py::_snapshot_payload``: send the whole
    state on every tick. Readers treat each event as authoritative, so a
    dropped frame doesn't require delta reconciliation. The Redis
    cancel flag is carried alongside the row so the UI can show
    "cancelling..." while the engine is still draining the node loop.
    """
    # ``mode="json"`` returns a dict whose values are JSON-safe
    # (datetimes as ISO strings, UUIDs as strings) without round-
    # tripping through ``model_dump_json() + json.loads()``. The 750ms
    # SSE cadence makes the parse cycle worth eliminating.
    payload = _run_read(session, run, include_unavailable=True).model_dump(mode="json")
    payload["cancel_requested"] = is_run_cancel_requested(run.id)
    return payload


@router.get("/runs/{run_id}/stream")
async def stream_pipeline_run(
    run_id: uuid.UUID,
    user: AuthUser = Depends(require_tenant_capability("tenant.pipeline.manage")),
) -> StreamingResponse:
    """Server-Sent Events stream of a managed pipeline run's evolving state.

    Polls ``ManagedPipelineRun`` (and its ``ManagedPipelineRunNode``
    children, joined inside ``_run_read``) on a 750ms cadence and emits
    one ``event: update`` per change. Closes the stream once the run
    reaches a terminal status, sending a final ``event: terminal`` so
    the client sees the closing transition rather than just an EOF.

    Mirrors the IngestionJob SSE pattern in ``backend/api/jobs.py``:
    auth is verified once at open, 15s ``event: ping`` heartbeats keep
    proxies (nginx) from idle-closing, and a 4h hard cap matches the
    Dramatiq actor's ``time_limit`` so we never leak connections on
    forgotten browser tabs.
    """
    with get_session() as session:
        _project, _stored_run = _load_run_project(session, run_id, user)

    async def event_generator() -> AsyncIterator[str]:
        last_payload: Optional[dict[str, Any]] = None
        loop = asyncio.get_event_loop()
        deadline = loop.time() + _RUN_STREAM_MAX_DURATION_SECONDS
        next_heartbeat = loop.time() + _RUN_STREAM_HEARTBEAT_INTERVAL_SECONDS

        while True:
            if loop.time() > deadline:
                yield format_sse("timeout", {"reason": "max_duration"})
                return

            with get_session() as session:
                try:
                    _project, current = _load_run_project(session, run_id, user)
                except HTTPException as exc:
                    if exc.status_code not in {403, 404}:
                        raise
                    yield format_sse("terminal", {"status": "gone"})
                    return
                payload = _run_snapshot_payload(session, current)
                status_value = current.status

            if payload != last_payload:
                yield format_sse("update", payload)
                last_payload = payload
                next_heartbeat = loop.time() + _RUN_STREAM_HEARTBEAT_INTERVAL_SECONDS

            if status_value in _RUN_TERMINAL_STATUSES:
                yield format_sse("terminal", payload)
                return

            if loop.time() >= next_heartbeat:
                yield format_sse("ping", {})
                next_heartbeat = loop.time() + _RUN_STREAM_HEARTBEAT_INTERVAL_SECONDS

            await asyncio.sleep(_RUN_STREAM_POLL_INTERVAL_SECONDS)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "X-Accel-Buffering": "no",
            "Cache-Control": "no-cache",
        },
    )


class PipelineRunCancelRequested(OpenResponse):
    status: Literal["cancel_requested"]


@router.post(
    "/runs/{run_id}/cancel",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=PipelineRunCancelRequested,
)
def cancel_pipeline_run(
    run_id: uuid.UUID,
    user: AuthUser = Depends(require_project_confined_tenant_capability("tenant.pipeline.manage")),
) -> dict[str, Any]:
    """Request cancellation of a running managed pipeline run.

    Sets ``lodge:pipeline_run_cancel:{run_id}`` in Redis; the execution
    engine reads that flag inside ``advance_pipeline_run`` at each node
    boundary and marks pending/running nodes ``cancelled``. For a
    connector_sync node that has an in-flight ingestion job, the engine
    also sets the underlying job's cancel flag so the live StreamReader
    exits cleanly at its next file boundary (see
    ``backend/core/connectors/runtime/stream_reader.py``).

    Returns 409 for already-terminal runs (cancelling a finished run is
    a no-op), 202 on success. We deliberately do not transition the DB
    row here — the engine owns those writes, and racing with it from
    the API path would risk overwriting a fresh terminal status.
    """
    with get_session() as session:
        _project, run = _load_run_project(session, run_id, user)
        if run.status in _RUN_TERMINAL_STATUSES:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"run already terminal ({run.status})",
            )
    set_run_cancel_flag(run_id)
    # Nudge the engine in the worker: the next advance will pick up the flag
    # right away rather than waiting for the scheduler's next tick.
    try:
        actor_id = parse_actor(user)
        with get_session() as session:
            _project, run = _load_run_project(session, run_id, user)
            enqueue_managed_pipeline_advance(
                run_id=run_id, actor_id=actor_id, tenant_id=run.tenant_id
            )
    except (
        ManagedPipelineConflictError,
        ManagedPipelineValidationError,
        ManagedPipelineNotFoundError,
    ):
        # The flag is set; the next scheduled advance will honour it.
        pass
    return {"status": "cancel_requested"}


@router.post("/runs/{run_id}/pause-live", status_code=status.HTTP_202_ACCEPTED)
def pause_live_pipeline_run(
    run_id: uuid.UUID,
    user: AuthUser = Depends(require_tenant_capability("tenant.pipeline.manage")),
) -> dict[str, Any]:
    """Disable a live stream trigger and cancel active runs for it."""

    now = datetime.now(timezone.utc)
    cancelled: list[uuid.UUID] = []
    with get_session() as session:
        _project, run = _load_run_project(session, run_id, user)
        if run.trigger_reason != ManagedPipelineTriggerType.STREAM.value or run.trigger_id is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="run is not attached to a live stream trigger",
            )
        trigger = session.get(ManagedPipelineTrigger, run.trigger_id)
        if trigger is None:
            raise HTTPException(status_code=404, detail="pipeline trigger not found")
        trigger.enabled = False
        session.add(trigger)

        active_runs = session.exec(
            select(ManagedPipelineRun)
            .where(ManagedPipelineRun.trigger_id == trigger.id)
            .where(ManagedPipelineRun.trigger_reason == ManagedPipelineTriggerType.STREAM.value)
            .where(col(ManagedPipelineRun.status).in_(OPEN_STREAM_RUN_STATUSES))
            .order_by(col(ManagedPipelineRun.created_at).desc())
        ).all()
        for active_run in active_runs:
            set_run_cancel_flag(active_run.id)
            nodes = {node.node_key: node for node in run_nodes_for_run(session, active_run.id)}
            cancel_pending_and_running(session, active_run, nodes, now)
            active_run.status = ManagedPipelineRunStatus.CANCELLED.value
            active_run.started_at = active_run.started_at or now
            active_run.completed_at = now
            active_run.terminal_error_summary = (
                active_run.terminal_error_summary or "live stream paused by operator"
            )
            session.add(active_run)
            release_run_events(session, active_run.id)
            cancelled.append(active_run.id)
        session.commit()
        trigger_id = trigger.id

    return {
        "status": "paused",
        "trigger_id": str(trigger_id),
        "cancelled_run_ids": [str(row_id) for row_id in cancelled],
    }


@router.post(
    "/definitions/{definition_id}/triggers/{trigger_id}/resume-live",
    response_model=ManagedPipelineRunRead,
    status_code=status.HTTP_202_ACCEPTED,
)
def resume_live_pipeline_trigger(
    definition_id: uuid.UUID,
    trigger_id: uuid.UUID,
    user: AuthUser = Depends(require_tenant_capability("tenant.pipeline.manage")),
) -> ManagedPipelineRunRead:
    """Enable a live stream trigger and start or return its active run."""

    actor_id = parse_actor(user)
    with get_session() as session:
        project, definition = _load_definition_project(session, definition_id, user)
        trigger = session.get(ManagedPipelineTrigger, trigger_id)
        if trigger is None or trigger.definition_id != definition.id:
            raise HTTPException(status_code=404, detail="pipeline trigger not found")
        if trigger.trigger_type != ManagedPipelineTriggerType.STREAM.value:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="trigger is not a live stream trigger",
            )
        # A stream trigger runs continuously, so it is exactly what pausing
        # automatic triggers is meant to stop. Without this the pause switch
        # would cover cron, interval, webhook, and connector-completion but
        # silently leave the one always-on trigger type running.
        if not definition.triggers_enabled:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    "automatic triggers are paused for this pipeline; "
                    "resume them before starting a live stream trigger"
                ),
            )
        try:
            run, created = start_or_reuse_stream_run(
                session,
                project=project,
                definition_id=definition.id,
                trigger_id=trigger.id,
                actor_id=actor_id,
            )
        except (
            ManagedPipelineConflictError,
            ManagedPipelineValidationError,
            ManagedPipelineNotFoundError,
        ) as exc:
            raise _to_http_error(exc) from exc
        trigger.enabled = True
        session.add(trigger)
        session.commit()
        session.refresh(run)
        read = _run_read(session, run, include_unavailable=True)
        if created:
            enqueue_managed_pipeline_advance(
                run_id=run.id, actor_id=actor_id, tenant_id=run.tenant_id
            )
        return read


@router.post(
    "/runs/{run_id}/cancel/clear",
    status_code=status.HTTP_204_NO_CONTENT,
    include_in_schema=False,
)
def _clear_pipeline_run_cancel_flag(
    run_id: uuid.UUID,
    user: AuthUser = Depends(require_tenant_capability("tenant.pipeline.manage")),
) -> None:
    """Internal: clear the cancel flag. Used by tests; not in OpenAPI."""
    with get_session() as session:
        _project, run = _load_run_project(session, run_id, user)
    clear_run_cancel_flag(run_id)
