"""The existing durable-run contract for publication qualification."""

import uuid
from datetime import timedelta
from typing import Any

from backend.core.runtime import RunKind
from backend.models.modeling.qualification import QUALIFICATION_STATUSES, ModelQualificationRun


def _actor() -> Any:
    from backend.workers.model_qualifications import run_model_qualification

    return run_model_qualification


def dispatch_qualification(*, run_id: uuid.UUID, project_branch_id: uuid.UUID | None) -> None:
    _actor().send_with_options(args=(str(run_id),), access_principal=None)


MODEL_QUALIFICATION_RUN_KIND = RunKind(
    name="model_qualification",
    model=ModelQualificationRun,
    statuses=QUALIFICATION_STATUSES,
    work_unit="check",
    lease_ttl=timedelta(minutes=3),
    heartbeat_interval=timedelta(seconds=30),
    reclaim_grace=timedelta(minutes=3),
    stall_after=timedelta(minutes=10),
    queued_stall_after=timedelta(minutes=2),
    max_duration=timedelta(hours=2),
    max_attempts=3,
    statement_timeout=timedelta(seconds=30),
    lock_timeout=timedelta(seconds=5),
    branch_scoped=False,
    dispatch=dispatch_qualification,
    offer_actor=_actor,
)
