"""Side-transaction progress publication for long asset-graph builds."""

from __future__ import annotations

import logging
import resource
import sys
import uuid
from datetime import datetime, timezone
from time import monotonic
from typing import Any, Callable

from backend.core.runtime.sessions import progress_session
from backend.models.assets.graph_executions import AssetGraphExecution
from backend.modules.asset_graph.runtime.deadline import (
    GraphExecutionCancelled,
    GraphExecutionDeadline,
)

logger = logging.getLogger(__name__)
_PUBLISH_INTERVAL_SECONDS = 5.0


class GraphProgressCancelled(GraphExecutionCancelled):
    """Raised at a graph window boundary after an operator cancellation."""


def process_rss_bytes() -> int:
    """Return the process high-water RSS in bytes on macOS and Linux."""
    value = int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    return value if sys.platform == "darwin" else value * 1024


class GraphProgress:
    """Publish bounded stage progress without sharing the build transaction."""

    def __init__(
        self,
        execution_id: uuid.UUID,
        *,
        session_factory: Callable[[], Any] = progress_session,
        clock: Callable[[], float] = monotonic,
        deadline: GraphExecutionDeadline | None = None,
    ) -> None:
        self.execution_id = execution_id
        self._session_factory = session_factory
        self._clock = clock
        self.deadline = deadline
        self._progress_at: datetime | None = None
        self._reported_stages: set[str] = set()
        self._stage: str | None = None
        self._stage_started = datetime.now(timezone.utc)
        self._last_publish: float | None = None
        self._stages: dict[str, dict[str, Any]] = {}
        self._stage_base_seconds: dict[str, float] = {}
        self._statements: list[dict[str, Any]] = []

    def check_cancelled(self) -> None:
        """Re-read cancellation after a database/provider interruption."""
        with self._session_factory() as session:
            row = session.get(AssetGraphExecution, self.execution_id)
            if row is not None and (
                row.cancel_requested_at is not None or row.status == "cancelled"
            ):
                raise GraphProgressCancelled(
                    f"asset graph execution {self.execution_id} was cancelled"
                )

    def record_sql(
        self,
        stage: str,
        sql: str,
        *,
        execute_db_wait_seconds: float = 0.0,
        fetch_db_wait_seconds: float = 0.0,
    ) -> None:
        """Retain complete bounded-statement timings for the next heartbeat."""
        stage_entry = self._stages.setdefault(
            stage,
            {
                "seconds": 0.0,
                "items": 0,
                "bytes": 0,
                "db_wait_seconds": 0.0,
                "rss_start_bytes": process_rss_bytes(),
                "rss_peak_bytes": process_rss_bytes(),
            },
        )
        stage_entry["db_wait_seconds"] += max(0.0, execute_db_wait_seconds + fetch_db_wait_seconds)
        for statement in reversed(self._statements):
            if statement["stage"] == stage and statement["sql"] == sql:
                statement["execute_db_wait_seconds"] += max(0.0, execute_db_wait_seconds)
                statement["fetch_db_wait_seconds"] += max(0.0, fetch_db_wait_seconds)
                return
        self._statements.append(
            {
                "stage": stage,
                "sql": sql,
                "execute_db_wait_seconds": max(0.0, execute_db_wait_seconds),
                "fetch_db_wait_seconds": max(0.0, fetch_db_wait_seconds),
                "items": 0,
                "bytes": 0,
                "heartbeat_at": datetime.now(timezone.utc).isoformat(),
            }
        )

    def report(
        self,
        stage: str,
        *,
        items: int | None = None,
        total: int | None = None,
        bytes_written: int = 0,
        db_wait_seconds: float = 0.0,
        current_sql: str | None = None,
        force: bool = False,
        allow_expired_deadline: bool = False,
    ) -> None:
        # Failed work still needs its elapsed time persisted after its budget
        # expires. This only permits a telemetry write, never another work step.
        if self.deadline is not None and not allow_expired_deadline:
            self.deadline.check()
        now_mono = self._clock()
        now = datetime.now(timezone.utc)
        changed = stage != self._stage
        entry = self._stages.setdefault(
            stage,
            {
                "seconds": 0.0,
                "items": 0,
                "bytes": 0,
                "db_wait_seconds": 0.0,
                "rss_start_bytes": process_rss_bytes(),
                "rss_peak_bytes": process_rss_bytes(),
            },
        )
        items = int(entry["items"]) if items is None else items
        total = int(entry.get("total", 0)) if total is None else total
        entry["total"] = max(0, total)
        advanced = (
            stage not in self._reported_stages
            or items > int(entry["items"])
            or bytes_written > int(entry["bytes"])
        )
        if advanced and not allow_expired_deadline:
            if self.deadline is not None:
                self.deadline.record_progress()
            self._progress_at = now
            self._reported_stages.add(stage)
        if changed:
            if self._stage is not None:
                previous = self._stages[self._stage]
                previous["seconds"] = self._stage_base_seconds.get(
                    self._stage,
                    float(previous["seconds"]),
                ) + max(0.0, (now - self._stage_started).total_seconds())
            self._stage = stage
            self._stage_started = now
            self._stage_base_seconds[stage] = float(entry["seconds"])
        entry["items"] = max(int(entry["items"]), int(items))
        entry["bytes"] = max(int(entry["bytes"]), int(bytes_written))
        entry["db_wait_seconds"] = max(float(entry["db_wait_seconds"]), float(db_wait_seconds))
        entry["rss_peak_bytes"] = max(int(entry["rss_peak_bytes"]), process_rss_bytes())
        entry["seconds"] = self._stage_base_seconds[stage] + max(
            0.0,
            (now - self._stage_started).total_seconds(),
        )
        for statement in reversed(self._statements):
            if statement["stage"] == stage:
                statement["items"] = max(int(statement["items"]), int(items))
                statement["bytes"] = max(int(statement["bytes"]), int(bytes_written))
                break
        complete = total > 0 and items >= total
        if not force and not changed and not complete and self._last_publish is not None:
            if now_mono - self._last_publish < _PUBLISH_INTERVAL_SECONDS:
                return
        telemetry = {
            "last_progress_at": self._progress_at.isoformat() if self._progress_at else None,
            "stages": self._stages,
            "statements": self._statements,
            "current_sql": current_sql,
            "rss_high_water_bytes": process_rss_bytes(),
        }
        if self.deadline is not None:
            telemetry["deadline_at"] = datetime.fromtimestamp(
                self.deadline.wall_expires_at,
                timezone.utc,
            ).isoformat()
        try:
            with self._session_factory() as session:
                row = session.get(AssetGraphExecution, self.execution_id)
                if row is None:
                    return
                if row.cancel_requested_at is not None or row.status == "cancelled":
                    raise GraphProgressCancelled(
                        f"asset graph execution {self.execution_id} was cancelled"
                    )
                if row.status != "running":
                    return
                row.stage = stage
                row.rows_processed = max(0, int(items))
                row.rows_total = max(0, int(total))
                row.active_stage_heartbeat_at = datetime.now(timezone.utc)
                if changed:
                    row.active_stage_started_at = self._stage_started
                row.telemetry = telemetry
                session.add(row)
                session.commit()
        except GraphProgressCancelled:
            raise
        except Exception:  # noqa: BLE001 - telemetry must not fail the graph
            logger.warning(
                "asset graph execution %s progress write failed",
                self.execution_id,
                exc_info=True,
            )
            return
        self._last_publish = now_mono


__all__ = ["GraphProgress", "GraphProgressCancelled", "process_rss_bytes"]
