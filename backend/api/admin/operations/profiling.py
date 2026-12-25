"""Admin-gated thread-dump endpoint.

Hang-diagnostics primitive: ``GET /api/admin/system/threads``
returns a process-wide snapshot of every live thread's current
stack. Enables operators to answer "where are all my workers
stuck?" without shell access to the running container.

Distinct from py-spy / pyinstrument (which sample CPU time over
a window) — this is a single-instant snapshot, free of runtime
overhead, and safe to hit on a production worker.

Security posture:

- **Admin-only.** Exposing code paths the process is currently
  executing is enough of a fingerprinting primitive that an
  unauthenticated caller could use it to identify the running
  codebase version, attack-surface shape, and loaded
  instrumentation. The admin gate matches every other
  ``/admin/system/*`` endpoint.

- **No frame locals.** ``frame.f_locals`` would dump database
  rows mid-processing, API keys staged in local variables,
  user emails, session tokens — the exact secrets admin auth
  is meant to protect against incidental leak. Each frame
  reports only ``[filename, lineno, function]``: enough for
  "thread X is stuck in line Y of file Z" diagnostics without
  PII risk.

- **Frame cap.** Up to 50 frames per thread. Runaway recursion
  can produce ~1000-frame stacks; capping bounds response size
  and keeps the dump usable in a log aggregator.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from backend.api.auth import require_system_admin
from backend.core.auth.base import AuthUser
from backend.core.observability.thread_snapshot import (
    MAX_FRAMES_PER_THREAD,
    ThreadSnapshot,
    snapshot_threads,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/admin/system", tags=["admin", "system"])


class ThreadDumpResponse(BaseModel):
    threads: list[ThreadSnapshot]
    thread_count: int
    max_frames_per_thread: int


@router.get("/threads", response_model=ThreadDumpResponse)
def thread_dump(
    _admin: AuthUser = Depends(require_system_admin),
) -> ThreadDumpResponse:
    """Return a process-wide thread dump. Admin-only.

    Each thread's frames are capped at
    ``MAX_FRAMES_PER_THREAD``; deeper stacks set
    ``truncated=true`` so the operator knows the bottom of the
    call chain is missing.

    Frame locals are intentionally NOT captured — they can
    contain secrets / PII / in-flight request payloads and
    there's no clean way to redact mid-dump.
    """
    snapshots = snapshot_threads()
    return ThreadDumpResponse(
        threads=snapshots,
        thread_count=len(snapshots),
        max_frames_per_thread=MAX_FRAMES_PER_THREAD,
    )
