"""Durable progress and cancellation for network preparation jobs."""

import time
import uuid
from datetime import datetime, timezone
from typing import Any

from backend.core.network.projections.binary.build_control import BinaryArtifactCancelled
from backend.models.workspaces.network_graph_artifact_requests import NetworkGraphArtifactRequest


class ArtifactMonitor:
    """Persist bounded progress and read cancellation outside the build session."""

    _PROGRESS_INTERVAL_SECONDS = 1.0

    def __init__(self, request_id: uuid.UUID) -> None:
        self.request_id = request_id
        self._last_progress = 0.0
        self._last_cancel_check = 0.0
        self._cancelled = False

    def record_sql(
        self,
        stage: str,
        sql: str,
        *,
        execute_db_wait_seconds: float = 0.0,
        fetch_db_wait_seconds: float = 0.0,
    ) -> None:
        """Satisfy the deadline scope's per-statement hook.

        The request row has no telemetry column and nothing reads per-stage
        waits for artifact builds, so this records nothing. It must exist: the
        scope calls it for every statement, and a monitor without it failed the
        build on its first query.
        """
        del stage, sql, execute_db_wait_seconds, fetch_db_wait_seconds

    def check_cancelled(self) -> None:
        """Re-read cancellation after a database interruption.

        Called by the deadline scope when a statement fails, so a cancel that
        landed as a statement timeout is reported as a cancellation rather than
        a build failure.
        """
        if self.cancel_requested_fresh():
            raise BinaryArtifactCancelled("network graph artifact packing cancelled")

    def progress(
        self,
        stage: str,
        rows_processed: int | None = None,
        rows_total: int | None = None,
        *,
        items: int | None = None,
        total: int | None = None,
        force: bool = False,
        **_: Any,
    ) -> None:
        # The eager builders report positional row counts; the disk-spooled
        # builders report keyword item counts plus a force bit at phase ends.
        # Accept both at this one worker boundary so every builder shares the
        # same durable progress/cancellation contract.
        if items is not None:
            rows_processed = items
        if total is not None:
            rows_total = total
        rows_processed = max(0, int(rows_processed or 0))
        now = time.monotonic()
        if (
            force
            or stage == "nodes_loaded"
            or stage == "edges_loaded"
            or (now - self._last_progress >= self._PROGRESS_INTERVAL_SECONDS)
        ):
            self._persist(stage, rows_processed, rows_total)
            self._last_progress = now

    def cancel_requested(self) -> bool:
        now = time.monotonic()
        if now - self._last_cancel_check < self._PROGRESS_INTERVAL_SECONDS:
            return self._cancelled
        self._last_cancel_check = now
        import backend.workers.runtime as runtime

        with runtime.get_session() as session:
            request = session.get(NetworkGraphArtifactRequest, self.request_id)
            self._cancelled = request is None or request.cancel_requested_at is not None
            return self._cancelled

    def cancel_requested_fresh(self) -> bool:
        """Read cancellation without the one-second progress coalescing."""
        self._last_cancel_check = 0.0
        return self.cancel_requested()

    def _persist(self, stage: str, rows_processed: int, rows_total: int | None) -> None:
        import backend.workers.runtime as runtime

        with runtime.get_session() as session:
            request = session.get(NetworkGraphArtifactRequest, self.request_id)
            if request is None:
                raise BinaryArtifactCancelled("network graph artifact request was removed")
            if request.cancel_requested_at is not None:
                raise BinaryArtifactCancelled("network graph artifact packing cancelled")
            request.stage = stage
            request.rows_processed = max(0, rows_processed)
            request.rows_total = rows_total
            request.heartbeat_at = datetime.now(timezone.utc)
            session.add(request)
            session.commit()
