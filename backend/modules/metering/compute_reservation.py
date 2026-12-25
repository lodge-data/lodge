"""Reserve an operation's worst-case compute for its tenant before it runs, or refuse it.

Model inference and Azure ML model runs both reserve ``compute_ms`` in a
control session committed before the work starts, so the reservation survives
a rollback of the caller's transaction and the reservation sweep settles it.
A read-only tenant, and a Free or Growth trial organization past its
compute, is refused with 402, and any other tenant at a hard compute allowance with 429.
"""

from __future__ import annotations

import uuid
from typing import Any

from backend.core.db.session import get_control_session
from backend.modules.metering.admission import AdmissionRefused
from backend.modules.metering.policy import HARD_PLAN_LIMITS
from backend.modules.metering.resources import admit_scoped_resources
from backend.modules.metering.write_gate import (
    BILLING_MESSAGES,
    BILLING_REFUSALS,
    hard_limit_message,
)


class ComputeRefused(Exception):
    """The tenant's compute allowance or billing state refuses the work."""

    def __init__(self, code: str, message: str, *, status_code: int) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


def reserve_compute(
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID | None,
    compute_ms: int,
    operation_id: uuid.UUID,
    kind: str,
    details: dict[str, Any],
) -> None:
    """Reserve ``compute_ms`` for ``operation_id``; ``details`` lands on every row."""
    try:
        with get_control_session() as control:
            rows = admit_scoped_resources(
                control,
                tenant_id=tenant_id,
                project_id=project_id,
                quantities={"compute_ms": compute_ms},
                operation_id=operation_id,
                kind=kind,
            )
            for row in rows:
                row.details = {**row.details, **details}
                control.add(row)
            control.commit()
    except AdmissionRefused as exc:
        if exc.reason in BILLING_REFUSALS:
            raise ComputeRefused(exc.reason, BILLING_MESSAGES[exc.reason], status_code=402) from exc
        if exc.reason in HARD_PLAN_LIMITS:
            message = hard_limit_message(exc.reason, exc.metric)
            raise ComputeRefused(exc.reason, message, status_code=402) from exc
        raise ComputeRefused(
            exc.reason, "This organization's compute allowance is used up", status_code=429
        ) from exc


__all__ = ["ComputeRefused", "reserve_compute"]
