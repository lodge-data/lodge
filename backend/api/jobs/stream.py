"""Job Server-Sent Events stream route."""

from __future__ import annotations

import asyncio
import uuid
from typing import AsyncIterator, Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse

from backend.api.auth import get_current_user
from backend.api.deps import get_session, verify_project_access
from backend.api.jobs.access import require_job_viewer
from backend.api.jobs.downstream import snapshot_payload
from backend.api.jobs.runtime import (
    STREAM_HEARTBEAT_INTERVAL_SECONDS,
    STREAM_MAX_DURATION_SECONDS,
    STREAM_POLL_INTERVAL_SECONDS,
    TERMINAL_STATUSES,
)
from backend.core.auth.base import AuthUser
from backend.core.io.sse import format_sse
from backend.models.connectors.ingestion_jobs import IngestionJob

router = APIRouter(prefix="/jobs", tags=["jobs"])


@router.get("/{job_id}/stream")
async def stream_job(
    job_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> StreamingResponse:
    """Server-Sent Events stream of a job's evolving state."""
    with get_session() as session:
        job = session.get(IngestionJob, job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Job not found")
        verify_project_access(session, job.project_id, user, capability="asset.read.metadata")
        require_job_viewer(job, user)

    async def event_generator() -> AsyncIterator[str]:
        last_payload: Optional[dict] = None
        loop = asyncio.get_event_loop()
        deadline = loop.time() + STREAM_MAX_DURATION_SECONDS
        next_heartbeat = loop.time() + STREAM_HEARTBEAT_INTERVAL_SECONDS

        while True:
            if loop.time() > deadline:
                yield format_sse("timeout", {"reason": "max_duration"})
                return

            with get_session() as session:
                current = session.get(IngestionJob, job_id)
                if current is None:
                    yield format_sse("terminal", {"status": "gone"})
                    return
                payload = snapshot_payload(current, session=session)
                status_value = current.status

            if payload != last_payload:
                yield format_sse("update", payload)
                last_payload = payload
                next_heartbeat = loop.time() + STREAM_HEARTBEAT_INTERVAL_SECONDS

            if status_value in TERMINAL_STATUSES:
                yield format_sse("terminal", payload)
                return

            if loop.time() >= next_heartbeat:
                yield format_sse("ping", {})
                next_heartbeat = loop.time() + STREAM_HEARTBEAT_INTERVAL_SECONDS

            await asyncio.sleep(STREAM_POLL_INTERVAL_SECONDS)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "X-Accel-Buffering": "no",
            "Cache-Control": "no-cache",
        },
    )
