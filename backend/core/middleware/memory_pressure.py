"""Keep an API replica serving under memory pressure instead of being OOM-killed.

Each API replica is one process in its own memory cgroup. When the cgroup's
working set reaches its limit the kernel kills the process, and every request
in flight on it fails with it. A burst of expensive reads can do that to every
replica at once, because the edge spreads the burst across them.

Above ``SHED_FRACTION`` of the limit this middleware admits a request only
while fewer than ``PRESSURE_CONCURRENCY`` requests are in flight in this
process. The others are refused with 503 and ``Retry-After``, before any of
their work starts. Below the fraction nothing is limited.

The replica never stops serving: Python does not hand freed heap back to the
operating system promptly, so usage can stay high long after the spike that
raised it, and a replica that refused everything above the line could refuse
forever. It serves at the reduced concurrency instead, which cannot pile up.

An event stream gives its slot back once its headers are sent. It holds a
connection for minutes, not a working set, and must not starve the slots.

Health and metrics routes are never refused, so a replica under pressure is
neither restarted by its health check nor invisible to monitoring.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

logger = logging.getLogger(__name__)

SHED_FRACTION = 0.8
PRESSURE_CONCURRENCY = 2
_SAMPLE_SECONDS = 0.25
_LOG_EVERY_SECONDS = 30.0
_CGROUP = Path("/sys/fs/cgroup")
_BUSY = JSONResponse(
    {"detail": "The server is busy. Try again shortly."},
    status_code=503,
    headers={"Retry-After": "2"},
)


@dataclass(frozen=True)
class MemoryReading:
    working_set: int
    limit: int

    @property
    def fraction(self) -> float:
        return self.working_set / self.limit


def read_cgroup_memory(root: Path = _CGROUP) -> MemoryReading | None:
    """The cgroup v2 working set and limit, or ``None`` when there is no limit.

    The working set leaves out inactive file cache, which the kernel reclaims
    before it kills anything (the figure ``docker stats`` reports). The total
    charge bounds the working set from above, so ``memory.stat`` is read only
    when the total alone is past ``SHED_FRACTION``.
    """

    try:
        limit_text = (root / "memory.max").read_text().strip()
        if limit_text == "max":
            return None
        limit = int(limit_text)
        current = int((root / "memory.current").read_text())
        if limit <= 0:
            return None
        if current < limit * SHED_FRACTION:
            return MemoryReading(working_set=current, limit=limit)
        stat = dict(line.split() for line in (root / "memory.stat").read_text().splitlines())
        inactive_file = int(stat.get("inactive_file", 0))
    except (OSError, ValueError):
        return None
    return MemoryReading(working_set=max(0, current - inactive_file), limit=limit)


class MemoryPressureMiddleware:
    """Bound in-flight requests while the replica is near its memory limit."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        reader: Callable[[], MemoryReading | None] = read_cgroup_memory,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.app = app
        self._reader = reader
        self._clock = clock
        self._in_flight = 0
        self._sampled_at = float("-inf")
        self._reading: MemoryReading | None = None
        self._logged_at = float("-inf")
        self._refused_since_log = 0

    def _pressure(self) -> MemoryReading | None:
        """The current reading when above ``SHED_FRACTION``, sampled at most every 250 ms."""

        now = self._clock()
        if now - self._sampled_at >= _SAMPLE_SECONDS:
            self._sampled_at = now
            self._reading = self._reader()
        reading = self._reading
        return reading if reading is not None and reading.fraction >= SHED_FRACTION else None

    def _log_refusal(self, reading: MemoryReading) -> None:
        self._refused_since_log += 1
        now = self._clock()
        if now - self._logged_at < _LOG_EVERY_SECONDS:
            return
        logger.warning(
            "API replica at %.0f%% of its memory limit (%d of %d bytes); "
            "refused %d request(s) to stay under it",
            reading.fraction * 100,
            reading.working_set,
            reading.limit,
            self._refused_since_log,
        )
        self._logged_at = now
        self._refused_since_log = 0

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or _is_exempt(scope["path"]):
            await self.app(scope, receive, send)
            return

        reading = self._pressure()
        if reading is not None and self._in_flight >= PRESSURE_CONCURRENCY:
            self._log_refusal(reading)
            await _BUSY(scope, receive, send)
            return

        self._in_flight += 1
        holding = True

        def release() -> None:
            nonlocal holding
            if holding:
                holding = False
                self._in_flight -= 1

        async def send_releasing_streams(message: Message) -> None:
            if message["type"] == "http.response.start" and _is_event_stream(message):
                release()
            await send(message)

        try:
            await self.app(scope, receive, send_releasing_streams)
        finally:
            release()


def _is_exempt(path: str) -> bool:
    return path == "/metrics" or path == "/healthz" or path.startswith("/healthz/")


def _is_event_stream(message: Message) -> bool:
    content_type = Headers(raw=message.get("headers", [])).get("content-type", "")
    return content_type.split(";", 1)[0].strip().lower() == "text/event-stream"
