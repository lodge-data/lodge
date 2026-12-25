"""Which project holds the materialization fair turn, and since when.

Shared by every worker process through one Redis hash, with this process's
own view as the fallback when Redis is unreachable. Turn order itself lives in
``fair_queue``.
"""

from __future__ import annotations

import logging
import threading
import uuid
from datetime import datetime, timedelta

from backend.core.clients import redis as redis_clients
from backend.core.runtime.fair_turns import Service
from backend.core.runtime.fair_turns import utc as _utc

logger = logging.getLogger(__name__)

#: How long one project may hold the turn, as this worker process sees it,
#: without any of its runs being claimed. A holder's offer can be live while
#: its message is not in the ready queue: metering parks an over-capacity
#: tenant's delivery on the delay queue for 60 seconds, and a rollout pause
#: defers offers. Without a bound every other delivery would refuse and
#: re-offer in a tight loop until the holder's message surfaced, and an
#: over-capacity tenant would stall every other tenant.
FAIR_HOLD_GRACE = timedelta(seconds=30)


class _TurnHolds:
    """When each project began holding the turn, shared by every worker process.

    A hold ends when the project's last claim moves past its start (wherever
    that claim happened), or when the project stops appearing in the order.
    The starts live in one Redis hash so the grace runs across Job
    executions: each execution is a fresh process that lives about as long as
    the grace, so a start kept in process memory never expired and a holder
    that could not claim stalled every tenant. When Redis cannot
    be read or written, this process keeps its own view, as before.
    """

    KEY = "lodge:materialization:fair_turn_holds"

    def __init__(self) -> None:
        self._since: dict[uuid.UUID, datetime] = {}
        self._lock = threading.Lock()

    def refresh(self, project_service: dict[uuid.UUID, Service]) -> None:
        """Load the shared starts and end the holds a claim or an empty queue ended."""
        shared = _shared_holds_read(self.KEY)
        with self._lock:
            if shared is not None:
                self._since = shared
            ended = [
                project_id
                for project_id, since in self._since.items()
                if (service := project_service.get(project_id)) is None
                or (service.last_claimed_at is not None and _utc(service.last_claimed_at) >= since)
            ]
            for project_id in ended:
                del self._since[project_id]
        if ended:
            _shared_holds_call("hdel", self.KEY, *(str(project_id) for project_id in ended))

    def expired(self, project_id: uuid.UUID, now: datetime) -> bool:
        with self._lock:
            since = self._since.get(project_id)
        return since is not None and now - since > FAIR_HOLD_GRACE

    def hold(self, project_id: uuid.UUID, now: datetime) -> None:
        with self._lock:
            self._since.setdefault(project_id, now)
        # NX: the first worker to see the hold sets its start for everyone.
        _shared_holds_call("hsetnx", self.KEY, str(project_id), now.isoformat())

    def clear(self) -> None:
        with self._lock:
            self._since.clear()
        _shared_holds_call("delete", self.KEY)


def _shared_holds_read(key: str) -> dict[uuid.UUID, datetime] | None:
    raw = _shared_holds_call("hgetall", key)
    if raw is None:
        return None
    holds: dict[uuid.UUID, datetime] = {}
    for project, since in raw.items():
        try:
            holds[uuid.UUID(project.decode())] = _utc(datetime.fromisoformat(since.decode()))
        except ValueError:
            # Not a hold this module wrote; it holds nothing.
            logger.warning("ignoring malformed fair turn hold %r", project)
    return holds


def _shared_holds_call(command: str, *args: str):
    """Run one Redis command on the shared holds; None when Redis is unreachable."""
    try:
        return getattr(redis_clients.get_redis(), command)(*args)
    except Exception:  # noqa: BLE001 - turn order is a preference, never a gate
        logger.warning("fair turn holds unavailable in Redis; using this process's view")
        return None


_holds = _TurnHolds()


__all__ = ["FAIR_HOLD_GRACE"]
