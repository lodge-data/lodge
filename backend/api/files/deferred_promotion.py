"""Persist document conversion before dispatching it to the ingestion worker."""

import uuid
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlmodel import col, select

from backend.api.deps import get_session
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.branch_visibility import owned_by_clause
from backend.core.project_branches.runtime import current_project_branch_argument
from backend.models.connectors.ingestion_jobs import IngestionJob
from backend.models.documents.documents import Document
from backend.models.file_asset import FileAsset
from backend.modules.library.destinations import DestinationUnavailable, capture_request_destination

from .schemas import FilePromotionResult


def enqueue_document_promotion(
    project_id: uuid.UUID, file_id: uuid.UUID, actor_id: uuid.UUID, user: AuthUser
) -> FilePromotionResult:
    from backend.workers.documents.file_promotion import promote_saved_file

    if user.principal_kind != "user" or user.granted_scopes is not None:
        raise HTTPException(
            403, "Background document conversion requires an interactive user session"
        )
    with get_session() as session:
        file = session.exec(
            select(FileAsset).where(FileAsset.id == file_id).with_for_update()
        ).one()
        try:
            destination = capture_request_destination(session, project_id, user)
        except DestinationUnavailable as error:
            raise HTTPException(404, str(error)) from error
        branch_id = current_project_branch_id()
        latest = session.exec(
            select(IngestionJob)
            .where(
                IngestionJob.project_id == project_id,
                owned_by_clause(IngestionJob, branch_id),
                IngestionJob.job_type == "file_promotion",
                col(IngestionJob.result_details)["source_file_id"].as_string() == str(file_id),
            )
            .order_by(col(IngestionJob.created_at).desc())
            .limit(1)
        ).first()
        if latest and latest.status in {"pending", "running"}:
            if latest.started_by != actor_id:
                raise HTTPException(409, "Document processing is already in progress")
            return FilePromotionResult(
                target_kind="document", status="pending", assets=[], job_id=latest.id
            )
        latest_details = (latest.result_details or {}) if latest else {}
        if (
            latest
            and latest.started_by == actor_id
            and latest.status == "complete"
            and latest_details.get("source_content_hash") == file.content_hash
        ):
            saved = FilePromotionResult.model_validate(
                {
                    **latest_details["promotion_result"],
                    "status": "existing",
                    "job_id": latest.id,
                }
            )
            documents = [session.get(Document, asset.id) for asset in saved.assets]
            if all(doc and doc.deleted_at is None and doc.archived_at is None for doc in documents):
                return saved
        job = IngestionJob(
            project_id=project_id,
            tenant_id=file.tenant_id,
            project_branch_id=branch_id,
            started_by=actor_id,
            job_type="file_promotion",
            total_files=1,
            result_details={
                "source_file_id": str(file.id),
                "source_content_hash": file.content_hash,
                "destination": destination.as_payload(),
                "phase_label": "Waiting to process document",
                "cancel_requested": False,
            },
        )
        session.add(job)
        session.commit()
        job_id = job.id
    try:
        promote_saved_file.send(str(job_id), current_project_branch_argument())
    except Exception as exc:
        with get_session() as session:
            failed_job = session.get(IngestionJob, job_id)
            if failed_job is not None:
                failed_job.status = "failed"
                failed_job.completed_at = datetime.now(timezone.utc)
                failed_job.error_message = (
                    "Document processing could not start. Retry from the saved file."
                )
                session.add(failed_job)
                session.commit()
        raise HTTPException(
            503, "File saved. Document processing could not start; retry from the file."
        ) from exc
    return FilePromotionResult(target_kind="document", status="pending", assets=[], job_id=job_id)
