"""Private file conversion jobs belong to the person who requested them."""

from fastapi import HTTPException

from backend.core.auth.base import AuthUser
from backend.models.connectors.ingestion_jobs import IngestionJob
from backend.modules.app_workspaces.compiler import JOB_TYPE as APP_BUILD_JOB_TYPE


def require_job_viewer(job: IngestionJob, user: AuthUser) -> None:
    # App builds contain the compiled source and are only readable through
    # the app-specific endpoint, which rechecks the workspace's audience.
    if job.job_type == APP_BUILD_JOB_TYPE:
        raise HTTPException(404, "Job not found")
    if job.job_type == "file_promotion" and (
        user.principal_kind != "user" or str(job.started_by) != str(user.user_id)
    ):
        raise HTTPException(404, "Job not found")
