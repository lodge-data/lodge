import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Optional, cast

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select as sa_select
from sqlmodel import col, select

from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import get_session
from backend.core.auth.base import AuthUser
from backend.core.jobs.failure_codes import ERROR_CODE_KEY, known_failure_code
from backend.models.connectors.configs import ConnectorConfig
from backend.models.projects.projects import Project

router = APIRouter()


class ConnectorRecentFailure(BaseModel):
    document_id: uuid.UUID
    title: str
    kind: str
    mime_type: str
    processing_error: Optional[str]
    updated_at: datetime


class ConnectorIngestionStatus(BaseModel):
    registered_media: int = 0
    registered_images: int = 0
    registered_audio: int = 0
    registered_video: int = 0
    registered_other_media: int = 0
    extracted_transcripts: int = 0
    pending_processing: int = 0
    failed_processing: int = 0
    recent_failures: list[ConnectorRecentFailure] = []


class AdminConnectorRow(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    project_name: str
    connector_type: str
    display_name: str
    status: str
    last_sync_at: Optional[datetime]
    consecutive_failures: int
    last_error_at: Optional[datetime]
    last_error_kind: Optional[str]
    # The most recent failed IngestionJob's error_message, when one
    # exists. The Source's ``categorize_error`` already runs the
    # response through ``truncate_error_message`` so this is bounded
    # in length and stripped of credentials by contract. Letting the
    # admin UI render this alongside ``last_error_kind`` closes the
    # loop on errors like "401 from CoinGecko" where the operator
    # otherwise only sees the static remediation paragraph.
    last_error_message: Optional[str]
    # The fixable cause of that failed job (``ai_not_configured``), if any.
    last_error_code: Optional[str] = None
    config_json: Optional[dict]
    last_sync_summary: Optional[dict]
    created_at: datetime
    ingestion_status: ConnectorIngestionStatus


@dataclass(frozen=True)
class _LastFailedJob:
    message: str
    error_code: Optional[str]


def _admin_connector_row(
    connector: ConnectorConfig,
    *,
    project_name: str,
    ingestion_status: ConnectorIngestionStatus,
    last_failed_job: Optional[_LastFailedJob],
) -> AdminConnectorRow:
    return AdminConnectorRow(
        id=connector.id,
        project_id=connector.project_id,
        project_name=project_name,
        connector_type=connector.connector_type,
        display_name=connector.display_name,
        status=connector.status,
        last_sync_at=connector.last_sync_at,
        consecutive_failures=connector.consecutive_failures,
        last_error_at=connector.last_error_at,
        last_error_kind=connector.last_error_kind,
        last_error_message=last_failed_job.message if last_failed_job else None,
        last_error_code=last_failed_job.error_code if last_failed_job else None,
        config_json=connector.config_json,
        last_sync_summary=connector.last_sync_summary,
        created_at=connector.created_at,
        ingestion_status=ingestion_status,
    )


def _connector_ingestion_statuses(
    session,
    connector_ids: list[uuid.UUID],
) -> dict[uuid.UUID, ConnectorIngestionStatus]:
    """Aggregate connector-linked document ingestion states for admin cards."""
    if not connector_ids:
        return {}

    from sqlalchemy import and_, case, func

    from backend.models.documents.documents import Document

    doc_connector_id = col(Document.connector_config_id)
    doc_id = col(Document.id)
    doc_title = col(Document.title)
    doc_kind = col(Document.kind)
    doc_mime_type = col(Document.mime_type)
    doc_processing_error = col(Document.processing_error)
    doc_processing_status = col(Document.processing_status)
    doc_updated_at = col(Document.updated_at)
    rows = session.exec(
        sa_select(
            doc_connector_id,
            func.sum(
                case(
                    (
                        and_(
                            doc_kind == "media",
                            doc_processing_status == "not_processed",
                        ),
                        1,
                    ),
                    else_=0,
                )
            ).label("registered_media"),
            func.sum(
                case(
                    (
                        and_(
                            doc_kind == "media",
                            doc_processing_status == "not_processed",
                            doc_mime_type.like("image/%"),
                        ),
                        1,
                    ),
                    else_=0,
                )
            ).label("registered_images"),
            func.sum(
                case(
                    (
                        and_(
                            doc_kind == "media",
                            doc_processing_status == "not_processed",
                            doc_mime_type.like("audio/%"),
                        ),
                        1,
                    ),
                    else_=0,
                )
            ).label("registered_audio"),
            func.sum(
                case(
                    (
                        and_(
                            doc_kind == "media",
                            doc_processing_status == "not_processed",
                            doc_mime_type.like("video/%"),
                        ),
                        1,
                    ),
                    else_=0,
                )
            ).label("registered_video"),
            func.sum(
                case(
                    (
                        and_(
                            doc_kind == "text",
                            doc_processing_status == "complete",
                        ),
                        1,
                    ),
                    else_=0,
                )
            ).label("extracted_transcripts"),
            func.sum(
                case(
                    (
                        doc_processing_status.in_(("pending", "running")),
                        1,
                    ),
                    else_=0,
                )
            ).label("pending_processing"),
            func.sum(case((doc_processing_status == "failed", 1), else_=0)).label(
                "failed_processing"
            ),
        )
        .where(doc_connector_id.in_(connector_ids))
        .group_by(doc_connector_id)
    ).all()

    # Fetch the most-recent failed documents per connector. Window
    # functions would be tighter but the row count stays small (5 ×
    # N connectors) and a single ORDER BY + Python truncation is
    # easier to follow than partition_by-rank in SQLAlchemy. The
    # generous `_FAILED_DOCS_SCAN_CAP` SQL limit bounds memory if one
    # connector has tens of thousands of failed docs while still
    # leaving room for evenly-distributed failures across many
    # connectors — exact-5-per-connector accuracy isn't worth the
    # window-function complexity for an admin-only diagnostic panel.
    _FAILED_DOCS_SCAN_CAP = 500
    failed_docs = session.execute(
        sa_select(
            doc_connector_id,
            doc_id,
            doc_title,
            doc_kind,
            doc_mime_type,
            doc_processing_error,
            doc_updated_at,
        )
        .where(doc_connector_id.in_(connector_ids))
        .where(doc_processing_status == "failed")
        .order_by(doc_updated_at.desc())
        .limit(_FAILED_DOCS_SCAN_CAP)
    ).all()
    recent_failures: dict[uuid.UUID, list[ConnectorRecentFailure]] = {}
    for cid, doc_id, title, kind, mime_type, processing_error, updated_at in failed_docs:
        if cid is None:
            continue
        bucket = recent_failures.setdefault(cid, [])
        if len(bucket) >= 5:
            continue
        bucket.append(
            ConnectorRecentFailure(
                document_id=doc_id,
                title=title,
                kind=kind,
                mime_type=mime_type,
                processing_error=processing_error,
                updated_at=updated_at,
            )
        )

    statuses: dict[uuid.UUID, ConnectorIngestionStatus] = {}
    for row in rows:
        connector_id = row[0]
        if connector_id is None:
            continue
        registered_media = int(row.registered_media or 0)
        registered_images = int(row.registered_images or 0)
        registered_audio = int(row.registered_audio or 0)
        registered_video = int(row.registered_video or 0)
        statuses[connector_id] = ConnectorIngestionStatus(
            registered_media=registered_media,
            registered_images=registered_images,
            registered_audio=registered_audio,
            registered_video=registered_video,
            registered_other_media=max(
                registered_media - registered_images - registered_audio - registered_video,
                0,
            ),
            extracted_transcripts=int(row.extracted_transcripts or 0),
            pending_processing=int(row.pending_processing or 0),
            failed_processing=int(row.failed_processing or 0),
            recent_failures=recent_failures.get(connector_id, []),
        )
    return statuses


def _last_failed_jobs(session, connector_ids: list[uuid.UUID]) -> dict[uuid.UUID, _LastFailedJob]:
    """For each connector, return the most-recent failed IngestionJob's
    error_message (already credential-safe + length-bounded by the
    Source's ``categorize_error`` -> ``truncate_error_message``) and the
    failure code stored with it.

    Used to enrich the admin connector list so the operator can read
    the actual upstream rejection text instead of just the categorical
    ``last_error_kind`` label.
    """
    if not connector_ids:
        return {}
    from backend.models.connectors.ingestion_jobs import IngestionJob

    job_connector_id = col(IngestionJob.connector_id)
    job_error_message = col(IngestionJob.error_message)
    job_completed_at = col(IngestionJob.completed_at)
    job_error_code = cast(Any, IngestionJob.result_details)[ERROR_CODE_KEY].astext
    rows = session.exec(
        select(
            job_connector_id,
            job_error_message,
            job_completed_at,
            job_error_code,
        )
        .where(job_connector_id.in_(connector_ids))
        .where(col(IngestionJob.status) == "failed")
        .where(job_error_message.is_not(None))
        .order_by(job_completed_at.desc())
    ).all()
    latest: dict[uuid.UUID, _LastFailedJob] = {}
    for connector_id, error_message, _completed_at, error_code in rows:
        if connector_id is None or connector_id in latest:
            continue
        if error_message:
            latest[connector_id] = _LastFailedJob(
                message=error_message, error_code=known_failure_code(error_code)
            )
    return latest


@router.get("/connectors", response_model=list[AdminConnectorRow])
def list_all_connectors(
    _admin: AuthUser = Depends(
        require_tenant_capability("tenant.integration.manage", read_tenant_records=True)
    ),
) -> list[AdminConnectorRow]:
    """List ALL connectors across all projects (admin-only).

    Joins project name for display. Excludes credentials. The
    ``last_error_message`` field is the most-recent failed
    IngestionJob's truncated error text -- safe to surface because
    Source.categorize_error stripped credentials and bounded length.
    """
    with get_session() as session:
        rows = session.exec(
            select(ConnectorConfig, Project.name)
            .join(Project, Project.id == ConnectorConfig.project_id)  # type: ignore[arg-type]
            .order_by(col(ConnectorConfig.created_at).desc())
        ).all()
        connector_ids = [c.id for c, _project_name in rows]
        ingestion_statuses = _connector_ingestion_statuses(session, connector_ids)
        last_failed_jobs = _last_failed_jobs(session, connector_ids)
        return [
            _admin_connector_row(
                c,
                project_name=project_name,
                ingestion_status=ingestion_statuses.get(c.id, ConnectorIngestionStatus()),
                last_failed_job=last_failed_jobs.get(c.id),
            )
            for c, project_name in rows
        ]


@router.get("/connectors/{connector_id}", response_model=AdminConnectorRow)
def get_admin_connector(
    connector_id: uuid.UUID,
    _admin: AuthUser = Depends(
        require_tenant_capability("tenant.integration.manage", read_tenant_records=True)
    ),
) -> AdminConnectorRow:
    """Read one admin connector row by id.

    The pipeline node inspector needs the same enriched shape as the
    all-connectors hub, but it only has a connector_id from the pipeline
    node config. Keep this under the admin router so callers get
    project_name, ingestion status, and last failed job text without a
    second client-side join.
    """

    with get_session() as session:
        row = session.exec(
            select(ConnectorConfig, Project.name)
            .join(Project, Project.id == ConnectorConfig.project_id)  # type: ignore[arg-type]
            .where(ConnectorConfig.id == connector_id)
        ).first()
        if row is None:
            raise HTTPException(status_code=404, detail="Connector not found")
        connector, project_name = row
        ingestion_statuses = _connector_ingestion_statuses(session, [connector.id])
        last_failed_jobs = _last_failed_jobs(session, [connector.id])
        return _admin_connector_row(
            connector,
            project_name=project_name,
            ingestion_status=ingestion_statuses.get(connector.id, ConnectorIngestionStatus()),
            last_failed_job=last_failed_jobs.get(connector.id),
        )


__all__ = ["router"]
