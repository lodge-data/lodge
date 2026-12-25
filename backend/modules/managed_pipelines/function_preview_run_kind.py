"""Durability and recovery contract for function previews."""

from datetime import timedelta

from backend.core.runtime import RunKind
from backend.models.function_previews import FUNCTION_PREVIEW_STATUSES, FunctionPreviewRun


def preview_actor():
    from backend.workers.function_previews import run_function_preview

    return run_function_preview


def dispatch_preview(*, run_id, project_branch_id):
    preview_actor().send_with_options(
        args=(str(run_id),),
        kwargs={"project_branch_id": str(project_branch_id) if project_branch_id else None},
        access_principal=None,
    )


FUNCTION_PREVIEW_RUN_KIND = RunKind(
    name="function_preview",
    model=FunctionPreviewRun,
    statuses=FUNCTION_PREVIEW_STATUSES,
    work_unit="phase",
    lease_ttl=timedelta(minutes=3),
    heartbeat_interval=timedelta(seconds=30),
    reclaim_grace=timedelta(minutes=3),
    stall_after=timedelta(minutes=8),
    queued_stall_after=timedelta(minutes=2),
    max_duration=timedelta(minutes=15),
    max_attempts=3,
    statement_timeout=timedelta(minutes=10),
    lock_timeout=timedelta(seconds=10),
    stage_field="phase",
    error_field="error",
    dispatch=dispatch_preview,
    offer_actor=preview_actor,
)
