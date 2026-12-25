"""What a connector sync leaves behind when it ends."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import Any

from sqlmodel import Session


def provider_retry_not_before(now: datetime, error: Any) -> datetime | None:
    """When the provider asked us to retry, if it did."""
    retry_after = getattr(error, "retry_after", None)
    return now + timedelta(seconds=retry_after) if retry_after and retry_after > 0 else None


def release_finished_job_events(session: Session, job_id: uuid.UUID | str) -> None:
    """Return webhook events the finished sync did not process to the connection's inbox."""
    from backend.models.connectors.ingestion_jobs import IngestionJob
    from backend.modules.managed_pipelines.dispatch.connector_events import release_job_events

    job = session.get(IngestionJob, uuid.UUID(str(job_id)))
    if job is not None:
        release_job_events(session, job)
