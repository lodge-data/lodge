"""Out-of-band progress reporting for single-transaction operations.

Revision activation runs in one transaction; anything it writes through
its own session stays invisible to pollers until commit — which is the
moment the operation is already done. The reporter here writes through
its OWN engine connection with an immediate commit per update, so admin
pollers see stages while the operation transaction is still open.

Failure isolation: progress is observability, never control flow. Any
error writing progress is swallowed after recording it on the reporter,
so a progress hiccup can never fail an activation.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Engine

from backend.models.base import utcnow
from backend.models.knowledge.operation_progress import (
    OPERATION_PROGRESS_COMPLETED,
    OPERATION_PROGRESS_FAILED,
    OPERATION_PROGRESS_RUNNING,
)

REVISION_ACTIVATION_KIND = "revision_activation"
_MIN_SECONDS_BETWEEN_WRITES = 0.2


class OperationProgressReporter:
    """Writes one operation's progress row through its own connection."""

    def __init__(
        self,
        engine: Engine,
        *,
        operation_kind: str,
        operation_id: uuid.UUID,
        tenant_id: uuid.UUID | None,
        project_id: uuid.UUID | None,
        project_branch_id: uuid.UUID | None = None,
    ) -> None:
        self._engine = engine
        self._operation_kind = operation_kind
        self._operation_id = operation_id
        self._tenant_id = tenant_id
        self._project_id = project_id
        self._project_branch_id = project_branch_id
        self._stages_completed = 0
        self._last_write = 0.0
        self.write_errors = 0

    def stage(self, name: str) -> None:
        self._stages_completed += 1
        now = time.monotonic()
        if now - self._last_write < _MIN_SECONDS_BETWEEN_WRITES:
            return
        self._last_write = now
        self._write(status=OPERATION_PROGRESS_RUNNING, stage=name)

    def complete(self, *, failed: bool = False, detail: str = "") -> None:
        self._write(
            status=OPERATION_PROGRESS_FAILED if failed else OPERATION_PROGRESS_COMPLETED,
            stage="failed" if failed else "done",
            detail=detail,
            completed=True,
        )

    def _write(
        self,
        *,
        status: str,
        stage: str,
        detail: str = "",
        completed: bool = False,
    ) -> None:
        try:
            with self._engine.begin() as connection:
                connection.execute(
                    text(
                        """
                        INSERT INTO operation_progress
                            (id, tenant_id, project_id, project_branch_id, operation_kind,
                             operation_id, status, stage, stages_completed,
                             detail, completed_at, created_at, updated_at)
                        VALUES
                            (gen_random_uuid(), :tenant_id, :project_id, :project_branch_id,
                             :operation_kind, :operation_id, :status, :stage,
                             :stages_completed, :detail, :completed_at,
                             now(), now())
                        ON CONFLICT (operation_kind, operation_id, project_branch_id)
                            DO UPDATE SET
                            status = EXCLUDED.status,
                            stage = EXCLUDED.stage,
                            stages_completed = GREATEST(
                                operation_progress.stages_completed,
                                EXCLUDED.stages_completed
                            ),
                            detail = EXCLUDED.detail,
                            completed_at = EXCLUDED.completed_at,
                            updated_at = now()
                        """
                    ),
                    {
                        "tenant_id": self._tenant_id,
                        "project_id": self._project_id,
                        "project_branch_id": self._project_branch_id,
                        "operation_kind": self._operation_kind,
                        "operation_id": self._operation_id,
                        "status": status,
                        "stage": stage[:128],
                        "stages_completed": self._stages_completed,
                        "detail": detail[:512],
                        "completed_at": utcnow() if completed else None,
                    },
                )
        except Exception:  # observability only — never fail the operation
            self.write_errors += 1


class ProgressReportingTimings(dict[str, Any]):
    """Stage-timings dict that marks every recorded stage boundary.

    Activation records stage timings via ``timings[name] = elapsed``;
    substituting this dict streams those exact stage boundaries to the
    out-of-band ``reporter`` and calls ``on_stage`` -- the owning run's
    cooperative cancel probe -- without touching the nineteen call sites.
    The reporter is observability and never raises; ``on_stage`` is control
    flow and may raise to abort the operation at that boundary.
    """

    def __init__(
        self,
        reporter: OperationProgressReporter | None = None,
        *,
        on_stage: Callable[[], None] | None = None,
    ) -> None:
        super().__init__()
        self._reporter = reporter
        self._on_stage = on_stage

    def __setitem__(self, key: str, value: Any) -> None:
        super().__setitem__(key, value)
        if self._reporter is not None:
            self._reporter.stage(key)
        if self._on_stage is not None:
            self._on_stage()


__all__ = [
    "OperationProgressReporter",
    "ProgressReportingTimings",
    "REVISION_ACTIVATION_KIND",
]
