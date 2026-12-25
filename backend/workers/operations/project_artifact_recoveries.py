"""Worker actor for project catalog recovery jobs."""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Any

import dramatiq
from sqlmodel import select

import backend.workers.runtime as runtime
from backend.core.ops.audit_log import record_event
from backend.core.ops.project_artifact_recovery import (
    ProjectArtifactRecoveryManifest,
    attach_table,
    ensure_connector,
    ensure_file,
    ensure_project,
)
from backend.core.tables.iceberg.catalog import get_catalog
from backend.models.access.users import User
from backend.models.operations.project_artifact_recoveries import (
    STATUS_CANCELLED,
    STATUS_CANCELLING,
    STATUS_FAILED,
    STATUS_QUEUED,
    STATUS_RUNNING,
    STATUS_SUCCEEDED,
    TERMINAL_STATUSES,
    ProjectArtifactRecovery,
)

logger = logging.getLogger(__name__)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _update(job_id: uuid.UUID, **values: Any) -> None:
    with runtime.get_session() as session:
        row = session.get(ProjectArtifactRecovery, job_id)
        if row is None:
            raise RuntimeError(f"project artifact recovery {job_id} no longer exists")
        for key, value in values.items():
            setattr(row, key, value)
        session.add(row)
        session.commit()


def _cancelled(job_id: uuid.UUID, *, progress: dict[str, Any]) -> bool:
    with runtime.get_session() as session:
        row = session.get(ProjectArtifactRecovery, job_id)
        if row is None:
            raise RuntimeError(f"project artifact recovery {job_id} no longer exists")
        if not row.cancel_requested:
            return False
        row.status = STATUS_CANCELLED
        row.completed_at = _utcnow()
        row.progress = {**progress, "phase": "cancelled"}
        session.add(row)
        session.commit()
        return True


def _claim_job(
    job_id: uuid.UUID,
) -> tuple[ProjectArtifactRecoveryManifest, dict[str, Any]] | None:
    with runtime.get_session() as session:
        row = session.exec(
            select(ProjectArtifactRecovery)
            .where(ProjectArtifactRecovery.id == job_id)
            .with_for_update()
        ).one_or_none()
        if row is None:
            raise RuntimeError(f"project artifact recovery {job_id} no longer exists")
        if row.status in TERMINAL_STATUSES:
            return None
        if row.cancel_requested or row.status == STATUS_CANCELLING:
            row.status = STATUS_CANCELLED
            row.completed_at = _utcnow()
            row.progress = {**dict(row.progress or {}), "phase": "cancelled"}
            session.add(row)
            session.commit()
            return None
        if row.status == STATUS_RUNNING:
            return None
        if row.status != STATUS_QUEUED:
            raise RuntimeError(
                f"project artifact recovery {job_id} has invalid status {row.status}"
            )
        manifest = ProjectArtifactRecoveryManifest.model_validate(row.manifest)
        progress = dict(row.progress or {})
        row.status = STATUS_RUNNING
        row.started_at = row.started_at or _utcnow()
        row.error_text = None
        session.add(row)
        session.commit()
        return manifest, progress


def _run(job_id: uuid.UUID) -> None:
    claimed = _claim_job(job_id)
    if claimed is None:
        return
    manifest, progress = claimed
    counts = {
        "projects_created": 0,
        "connectors_created": 0,
        "files_created": 0,
        "tables_created": 0,
        "artifacts_reused": 0,
    }

    progress = {"phase": "project", "completed": 0, "total": 1}
    _update(job_id, progress=progress)
    with runtime.get_session() as session:
        job = session.get(ProjectArtifactRecovery, job_id)
        assert job is not None
        _row, created = ensure_project(session, job=job, spec=manifest.project)
        counts["projects_created" if created else "artifacts_reused"] += 1
        session.commit()
    progress = {**progress, "completed": 1}
    _update(job_id, progress=progress)
    if _cancelled(job_id, progress=progress):
        return

    for index, connector_spec in enumerate(manifest.connectors, start=1):
        progress = {
            "phase": "connectors",
            "completed": index - 1,
            "total": len(manifest.connectors),
            "current_artifact_id": str(connector_spec.id),
        }
        _update(job_id, progress=progress)
        if _cancelled(job_id, progress=progress):
            return
        with runtime.get_session() as session:
            job = session.get(ProjectArtifactRecovery, job_id)
            assert job is not None
            created = ensure_connector(session, job=job, spec=connector_spec)
            counts["connectors_created" if created else "artifacts_reused"] += 1
            session.commit()
        progress = {**progress, "completed": index}
        _update(job_id, progress=progress)
        if _cancelled(job_id, progress=progress):
            return

    for index, file_spec in enumerate(manifest.files, start=1):
        progress = {
            "phase": "files",
            "completed": index - 1,
            "total": len(manifest.files),
            "current_artifact_id": str(file_spec.id),
        }
        _update(job_id, progress=progress)
        if _cancelled(job_id, progress=progress):
            return
        with runtime.get_session() as session:
            job = session.get(ProjectArtifactRecovery, job_id)
            assert job is not None
            created = ensure_file(session, job=job, spec=file_spec)
            counts["files_created" if created else "artifacts_reused"] += 1
            session.commit()
        progress = {**progress, "completed": index}
        _update(job_id, progress=progress)
        if _cancelled(job_id, progress=progress):
            return

    if _cancelled(job_id, progress=progress):
        return
    catalog = get_catalog()
    for index, table_spec in enumerate(manifest.tables, start=1):
        progress = {
            "phase": "tables",
            "completed": index - 1,
            "total": len(manifest.tables),
            "current_artifact_id": str(table_spec.id),
        }
        _update(job_id, progress=progress)
        if _cancelled(job_id, progress=progress):
            return
        with runtime.get_session() as session:
            job = session.get(ProjectArtifactRecovery, job_id)
            assert job is not None
            created = attach_table(session, catalog=catalog, job=job, spec=table_spec)
            counts["tables_created" if created else "artifacts_reused"] += 1
            session.commit()
        progress = {**progress, "completed": index}
        _update(job_id, progress=progress)
        if _cancelled(job_id, progress=progress):
            return

    if _cancelled(job_id, progress=progress):
        return
    progress = {
        "phase": "complete",
        "completed": len(manifest.tables),
        "total": len(manifest.tables),
    }
    with runtime.get_session() as session:
        job = session.get(ProjectArtifactRecovery, job_id)
        assert job is not None
        job.status = STATUS_SUCCEEDED
        job.completed_at = _utcnow()
        job.progress = progress
        job.result = counts
        session.add(job)
        user = session.get(User, job.requested_by)
        record_event(
            session=session,
            event_type="dr.project_artifact_recovery.complete",
            actor_email=user.email if user else None,
            target_type="project",
            target_id=str(job.target_project_id),
            details={"recovery_id": str(job.id), **counts},
            required=True,
        )
        session.commit()


@dramatiq.actor(max_retries=0, queue_name="background")
def run_project_artifact_recovery(job_id: str) -> None:
    recovery_id = uuid.UUID(job_id)
    try:
        _run(recovery_id)
    except Exception as exc:
        logger.exception("project artifact recovery %s failed", recovery_id)
        try:
            _update(
                recovery_id,
                status=STATUS_FAILED,
                completed_at=_utcnow(),
                error_text=str(exc),
            )
        except Exception:
            logger.exception("could not persist recovery failure for %s", recovery_id)
        raise


__all__ = ["run_project_artifact_recovery"]
