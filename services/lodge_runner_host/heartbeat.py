"""Background heartbeat for one claimed run."""

from __future__ import annotations

import threading
from typing import Any

from .client import LodgeClient
from .errors import (
    LeaseLost,
    LodgeRequestError,
    LodgeUnauthorized,
    LodgeUnavailable,
    ProtocolError,
    RunAborted,
)
from .logs import get_logger

log = get_logger(__name__)

_JOIN_SECONDS = 30.0
METRICS_BATCH = 1000


class ProgressState:
    """Thread-safe phase/progress that the next heartbeat reports."""

    def __init__(self, phase: str) -> None:
        self._lock = threading.Lock()
        self._phase = phase
        self._percent: float | None = None
        self._message: str | None = None
        self._metrics: list[dict[str, Any]] = []

    def set_phase(self, phase: str, message: str | None = None) -> None:
        with self._lock:
            self._phase = phase
            self._percent = None
            self._message = message

    def apply(self, update: dict[str, Any]) -> None:
        """Merge fields from a validated progress update."""
        with self._lock:
            if "phase" in update:
                self._phase = update["phase"]
            if "percent" in update:
                self._percent = update["percent"]
            if "message" in update:
                self._message = update["message"]
            if "metrics" in update:
                self._metrics.extend(update["metrics"])
        for reason in update.get("metrics_refused", ()):
            log.warning("entrypoint reported a metric Lodge cannot store: %s", reason)

    def take_metrics(self) -> list[dict[str, Any]]:
        """Every metric point reported since the last call."""
        with self._lock:
            taken, self._metrics = self._metrics, []
            return taken

    def return_metrics(self, points: list[dict[str, Any]]) -> None:
        """Put back points that could not be delivered, ahead of newer ones."""
        with self._lock:
            self._metrics = points + self._metrics

    def snapshot(self) -> tuple[str, dict[str, Any]]:
        with self._lock:
            return self._phase, {"message": self._message, "percent": self._percent}


class RunSignals:
    """Stop requests raised by heartbeats (cancel, lease loss) or the host (shutdown)."""

    def __init__(self, shutdown: threading.Event) -> None:
        self._shutdown = shutdown
        self.cancel_requested = threading.Event()
        self.lease_lost = threading.Event()

    def reason(self) -> str | None:
        """The most important pending stop reason, if any."""
        if self.lease_lost.is_set():
            return RunAborted.LEASE_LOST
        if self.cancel_requested.is_set():
            return RunAborted.CANCELLED
        if self._shutdown.is_set():
            return RunAborted.SHUTDOWN
        return None

    def checkpoint(self) -> None:
        """Raise RunAborted when work must stop."""
        reason = self.reason()
        if reason is not None:
            raise RunAborted(reason)


class Heartbeat:
    """Sends heartbeats every interval until stopped or the lease is lost."""

    def __init__(
        self,
        client: LodgeClient,
        run_id: str,
        lease_token: str,
        interval_seconds: float,
        progress: ProgressState,
        signals: RunSignals,
    ) -> None:
        self._client = client
        self._run_id = run_id
        self._lease_token = lease_token
        self._interval = interval_seconds
        self._progress = progress
        self._signals = signals
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, name=f"heartbeat-{run_id}", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread.ident is not None:
            self._thread.join(timeout=_JOIN_SECONDS)
            if self._thread.is_alive():
                log.warning("heartbeat thread did not stop within %.0fs", _JOIN_SECONDS)

    def _loop(self) -> None:
        while not self._stop.is_set():
            self._beat()
            self.flush_metrics()
            self._stop.wait(self._interval)

    def flush_metrics(self) -> None:
        """Deliver every pending metric point; a point Lodge refuses is logged and dropped."""
        points = self._progress.take_metrics()
        for start in range(0, len(points), METRICS_BATCH):
            batch = points[start : start + METRICS_BATCH]
            try:
                self._client.send_metrics(self._run_id, self._lease_token, batch)
            except LeaseLost as exc:
                log.warning("run %s: %s; metrics not delivered", self._run_id, exc)
                self._signals.lease_lost.set()
                return
            except LodgeUnavailable as exc:
                log.warning("run %s: metrics not delivered yet: %s", self._run_id, exc)
                self._progress.return_metrics(points[start:])
                return
            except (LodgeRequestError, LodgeUnauthorized, ProtocolError) as exc:
                log.error(
                    "run %s: Lodge refused %d metric points and they are dropped: %s",
                    self._run_id,
                    len(batch),
                    exc,
                )

    def _beat(self) -> None:
        phase, progress = self._progress.snapshot()
        try:
            cancel = self._client.heartbeat(
                self._run_id, self._lease_token, phase, progress, interrupt=self._stop
            )
        except LeaseLost as exc:
            log.warning("run %s: %s; stopping work without completing", self._run_id, exc)
            self._signals.lease_lost.set()
            self._stop.set()
            return
        except LodgeUnavailable as exc:
            if not self._stop.is_set():
                log.warning("run %s: heartbeat not delivered: %s", self._run_id, exc)
            return
        except (LodgeRequestError, LodgeUnauthorized, ProtocolError) as exc:
            log.error("run %s: heartbeat rejected: %s", self._run_id, exc)
            return
        except Exception:
            log.exception("run %s: unexpected heartbeat error", self._run_id)
            return
        if cancel and not self._signals.cancel_requested.is_set():
            log.info("run %s: Lodge requested cancellation", self._run_id)
            self._signals.cancel_requested.set()
