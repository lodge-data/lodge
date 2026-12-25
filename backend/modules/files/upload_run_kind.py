"""Recoverable worker lifecycle for checking and saving a completed transfer."""

from datetime import timedelta

from backend.core.runtime import RunKind
from backend.models.file_upload_sessions import UPLOAD_FINALIZATION_STATUSES, FileUploadSession


def upload_actor():
    from backend.workers.documents.file_upload import finalize_file_upload

    return finalize_file_upload


def dispatch_upload(*, run_id, project_branch_id):
    upload_actor().send(str(run_id), str(project_branch_id) if project_branch_id else None)


UPLOAD_RUN_KIND = RunKind(
    name="file_upload",
    model=FileUploadSession,
    statuses=UPLOAD_FINALIZATION_STATUSES,
    work_unit="byte",
    lease_ttl=timedelta(minutes=5),
    heartbeat_interval=timedelta(seconds=20),
    reclaim_grace=timedelta(minutes=5),
    stall_after=timedelta(minutes=10),
    queued_stall_after=timedelta(minutes=5),
    max_duration=timedelta(hours=4),
    max_attempts=3,
    statement_timeout=timedelta(minutes=5),
    lock_timeout=timedelta(seconds=5),
    stage_field="phase",
    error_field="error_message",
    dispatch=dispatch_upload,
    offer_actor=upload_actor,
)
