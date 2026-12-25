"""Worker-backed conversion of a stored, scanned File into a Document."""

import logging
import uuid
from asyncio import AbstractEventLoop
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import ContextManager

import dramatiq
from dramatiq.middleware import Shutdown, TimeLimitExceeded
from sqlmodel import Session, select

from backend.core.auth.base import AuthUser
from backend.core.auth.project_access import verify_project_access
from backend.core.ingestion.codex_pdf_extraction import CodexVisionExtractionCancelled
from backend.core.ingestion.pipeline import IngestionPipeline
from backend.core.ingestion.results import IngestionCancelled
from backend.core.middleware.library_context import DeferredDestination, deferred_destination_scope
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.core.policies.compliance_gates import (
    ProjectPolicyOperation,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.models.access.users import User
from backend.models.connectors.ingestion_jobs import IngestionJob
from backend.models.file_asset import FileAsset
from backend.modules.assets import AssetKind
from backend.modules.files.document_promotion import promote_document
from backend.modules.object_storage import get_object_storage, project_storage_scope
from backend.modules.permissions.data_access.record_admission import hidden_ids

logger = logging.getLogger(__name__)


@dramatiq.actor(queue_name="connectors", max_retries=0, time_limit=3_600_000, notify_shutdown=True)
def promote_saved_file(job_id: str, project_branch_id: str | None = None) -> None:
    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.core.project_branches.runtime import resolve_project_branch_argument
    from backend.workers import runtime
    from backend.workers.documents.events import announce_documents_ingested

    with selected_branch_scope(resolve_project_branch_argument(project_branch_id)):
        runtime.refresh_settings_overrides()
        run_file_promotion(
            job_id,
            get_session=runtime.get_session,
            update_job=lambda jid, **values: runtime.update_job(
                jid, session_factory=runtime.get_session, **values
            ),
            get_pipeline=lambda: runtime.get_pipeline(runtime.get_session),
            get_loop=runtime.get_loop,
            announce=lambda project, **values: announce_documents_ingested(
                session_factory=runtime.get_session, project_id=project, **values
            ),
        )


def run_file_promotion(
    job_id: str,
    *,
    get_session: Callable[[], ContextManager[Session]],
    update_job: Callable[..., None],
    get_pipeline: Callable[[], IngestionPipeline],
    get_loop: Callable[[], AbstractEventLoop],
    announce: Callable[..., None],
) -> None:
    jid = uuid.UUID(job_id)

    def cancelled() -> bool:
        with get_session() as session:
            current = session.get(IngestionJob, jid)
            return (
                current is None
                or current.status == "cancelled"
                or bool((current.result_details or {}).get("cancel_requested"))
            )

    try:
        with get_session() as session:
            job = session.exec(
                select(IngestionJob).where(IngestionJob.id == jid).with_for_update()
            ).first()
            if job is None or job.job_type != "file_promotion" or job.status != "pending":
                return
            project_id, actor_id, tenant_id = job.project_id, job.started_by, job.tenant_id
            details = dict(job.result_details or {})
            person = session.get(User, actor_id)
            if person is None or not person.is_active:
                raise PermissionError("The uploader no longer has access")
            user = AuthUser(
                user_id=str(actor_id),
                email=person.email,
                display_name=person.display_name,
                is_admin=person.is_admin,
                tenant_id=person.tenant_id,
            )
            job.status = "running"
            job.started_at = datetime.now(timezone.utc)
            session.add(job)
            session.commit()
        with (
            tenant_scope(tenant_id),
            principal_scope(AccessPrincipal("user", str(actor_id), system_admin=user.is_admin)),
            deferred_destination_scope(DeferredDestination.from_payload(details["destination"])),
        ):
            if cancelled():
                raise IngestionCancelled()
            with get_session() as session:
                project = verify_project_access(
                    session, project_id, user, capability="asset.write.content"
                )
                verify_project_access(session, project_id, user, capability="asset.read.content")
                verify_project_irb_active(
                    session, project_id, operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT
                )
                verify_project_export_controls(
                    session, project_id, user, operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT
                )
                file_id = uuid.UUID(details["source_file_id"])
                file = visible_scoped_row_or_none(session, FileAsset, file_id)
                if (
                    file is None
                    or file.deleted_at is not None
                    or file.project_id != project_id
                    or file.tenant_id != tenant_id
                    or project.tenant_id != tenant_id
                    or file.content_hash != details["source_content_hash"]
                    or hidden_ids(session, project_id, AssetKind.FILE, [file_id])
                ):
                    raise PermissionError("The source file changed or is no longer available")
                blob_key, filename, content_type, name = (
                    file.blob_key,
                    file.filename,
                    file.content_type,
                    file.name,
                )
            update_job(
                jid,
                status="running",
                started_at=datetime.now(timezone.utc),
                result_details={"phase_label": "Reading saved file"},
            )
            with project_storage_scope(tenant_id, project_id):
                data = get_object_storage().get(blob_key)
            if cancelled():
                raise IngestionCancelled()
            result = get_loop().run_until_complete(
                promote_document(
                    pipeline=get_pipeline(),
                    session_factory=get_session,
                    project_id=project_id,
                    file_id=file_id,
                    actor_id=actor_id,
                    tenant_id=tenant_id,
                    filename=filename,
                    content_type=content_type,
                    display_name=name,
                    data=data,
                    source_path=f"file-promotion:{file_id}:{actor_id}{Path(filename).suffix.lower()}",
                    should_cancel=cancelled,
                    on_progress=lambda progress: update_job(jid, result_details=progress),
                )
            )
            update_job(
                jid,
                status="complete",
                completed_at=datetime.now(timezone.utc),
                processed_files=1,
                result_details={"phase_label": "Document ready", "promotion_result": result},
            )
            announce(
                project_id, started_by=actor_id, document_ids=[uuid.UUID(result["assets"][0]["id"])]
            )
    except (IngestionCancelled, CodexVisionExtractionCancelled):
        update_job(
            jid,
            status="cancelled",
            completed_at=datetime.now(timezone.utc),
            result_details={"phase_label": "Document processing cancelled"},
        )
    except (Exception, Shutdown, TimeLimitExceeded) as exc:
        logger.exception("Document conversion failed for job %s", jid)
        update_job(
            jid,
            status="failed",
            completed_at=datetime.now(timezone.utc),
            failed_files=1,
            error_message="Document processing failed. The original file is saved; retry.",
            failure=exc,
        )
