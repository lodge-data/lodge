"""What a stopping worker does about the resumable runs it is executing.

dramatiq raises ``Shutdown`` in an opted-in actor when the worker stops, but
the exception lands only when the actor next runs Python code. A statement
that outlasts the shutdown grace is SIGKILLed with the process and its actor
never sees the exception. The hook here runs first, in the worker's own
shutdown path, so the next executor can tell a deploy from a crash
(``backend.modules.managed_pipelines.runs.handoff``).
"""

from __future__ import annotations

import logging
from typing import Any

import dramatiq

logger = logging.getLogger(__name__)


class ShutdownMarkersMiddleware(dramatiq.Middleware):
    def before_worker_shutdown(self, broker: Any, worker: Any) -> None:
        from backend.modules.managed_pipelines.runs.handoff import mark_inflight_for_shutdown

        try:
            mark_inflight_for_shutdown()
        except Exception:  # noqa: BLE001 - shutdown must proceed
            logger.exception("Could not record in-flight runs at worker shutdown")


class ChatHandoverMiddleware(dramatiq.Middleware):
    """Save the chat turns this worker runs and queue them for the next one."""

    def before_worker_shutdown(self, broker: Any, worker: Any) -> None:
        from backend.workers.agent_goals import hand_over_chats

        try:
            hand_over_chats()
        except Exception:  # noqa: BLE001 - the scheduler still resumes the chats
            logger.exception("Could not hand over chats at worker shutdown")


__all__ = ["ChatHandoverMiddleware", "ShutdownMarkersMiddleware"]
