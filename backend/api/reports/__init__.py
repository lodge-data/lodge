"""Per-project report CRUD + export endpoints.

Routes (all gated by :func:`verify_project_access`):

- ``GET    /projects/{project_id}/reports`` — list summaries (no body)
- ``POST   /projects/{project_id}/reports`` — create with validated refs
- ``GET    /projects/{project_id}/reports/{report_id}`` — read full
- ``PUT    /projects/{project_id}/reports/{report_id}`` — partial update
- ``DELETE /projects/{project_id}/reports/{report_id}`` — hard delete
  (idempotent: 204 even when the row is already gone)
- ``GET    /projects/{project_id}/reports/{report_id}/export?format=`` —
  stream a rendered PDF or DOCX of the report

Every mutating write emits a ``report.{created,updated,deleted}``
:class:`DomainEvent` so the activity feed picks reports up for free.
"""

from __future__ import annotations

import re
import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    parse_actor,
    verify_project_access,
    verify_project_capability,
    verify_project_export_controls,
)
from backend.core.auth.base import AuthUser
from backend.models.documents.reports import (
    Report,
    ReportCreate,
    ReportRead,
    ReportSummary,
    ReportUpdate,
)
from backend.modules.events.bus import build_domain_event, publish_and_persist
from backend.modules.reports import (
    InvalidAssetRefError,
    ReportNotFoundError,
    ReportVersionConflictError,
    build_asset_label_lookup,
    create_report,
    delete_report,
    get_report,
    list_reports,
    render_docx,
    render_pdf,
    update_report,
)

ExportFormat = Literal["pdf", "docx"]

_CONTENT_TYPES: dict[str, str] = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}

# Trim to characters that every major OS + browser download dialog
# will accept unescaped. No spaces, no quotes, no slashes, no
# control bytes. Anything else becomes "_" so the filename stays
# human-readable without needing RFC 5987 encoding in the header.
_FILENAME_SAFE_RE = re.compile(r"[^A-Za-z0-9._-]+")


def _safe_filename(title: str, extension: str) -> str:
    scrubbed = _FILENAME_SAFE_RE.sub("_", title).strip("._-") or "report"
    # Cap to 100 chars so ridiculously long titles don't blow past
    # Windows' 255-char path limit once other path segments are
    # prepended by the browser's download dir.
    return f"{scrubbed[:100]}.{extension}"


router = APIRouter(prefix="/projects/{project_id}/reports", tags=["reports"])


def _summary(report: Report) -> ReportSummary:
    return ReportSummary(
        id=report.id,
        project_id=report.project_id,
        title=report.title,
        asset_ref_count=len(report.asset_refs or []),
        version=report.version,
        updated_by=report.updated_by,
        created_at=report.created_at,
        updated_at=report.updated_at,
    )


@router.get("", response_model=list[ReportSummary])
def list_project_reports(
    project_id: uuid.UUID,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    user: AuthUser = Depends(get_current_user),
) -> list[ReportSummary]:
    with get_session() as session:
        verify_project_access(session, project_id, user, capability="asset.read.metadata")
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )
        rows = list_reports(session, project_id, limit=limit, offset=offset)
        return [_summary(r) for r in rows]


@router.post("", response_model=ReportRead, status_code=status.HTTP_201_CREATED)
def create_project_report(
    project_id: uuid.UUID,
    body: ReportCreate,
    user: AuthUser = Depends(get_current_user),
) -> ReportRead:
    with get_session() as session:
        verify_project_access(session, project_id, user, capability="asset.read.content")
        verify_project_capability(session, project_id, user, "asset.write.content")
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        actor_id = parse_actor(user)
        try:
            report = create_report(session, project_id, body, actor_id=actor_id)
        except InvalidAssetRefError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        publish_and_persist(
            session,
            build_domain_event(
                verb="report.created",
                project_id=project_id,
                actor_id=actor_id,
                payload={"report_id": str(report.id), "title": report.title},
            ),
        )
        session.commit()
        session.refresh(report)
        return ReportRead.model_validate(report)


@router.get("/{report_id}", response_model=ReportRead)
def read_project_report(
    project_id: uuid.UUID,
    report_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> ReportRead:
    with get_session() as session:
        verify_project_access(session, project_id, user, capability="asset.read.content")
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
        )
        try:
            report = get_report(session, project_id, report_id)
        except ReportNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        return ReportRead.model_validate(report)


@router.put("/{report_id}", response_model=ReportRead)
def update_project_report(
    project_id: uuid.UUID,
    report_id: uuid.UUID,
    body: ReportUpdate,
    user: AuthUser = Depends(get_current_user),
) -> ReportRead:
    with get_session() as session:
        verify_project_access(session, project_id, user, capability="asset.read.content")
        verify_project_capability(session, project_id, user, "asset.write.content")
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        actor_id = parse_actor(user)
        try:
            report = update_report(session, project_id, report_id, body, actor_id=actor_id)
        except ReportNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except ReportVersionConflictError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        except InvalidAssetRefError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        publish_and_persist(
            session,
            build_domain_event(
                verb="report.updated",
                project_id=project_id,
                actor_id=actor_id,
                payload={"report_id": str(report.id), "version": report.version},
            ),
        )
        session.commit()
        session.refresh(report)
        return ReportRead.model_validate(report)


@router.delete("/{report_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_project_report(
    project_id: uuid.UUID,
    report_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> None:
    with get_session() as session:
        verify_project_access(session, project_id, user, capability="asset.read.content")
        verify_project_capability(session, project_id, user, "asset.write.content")
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        actor_id = parse_actor(user)
        try:
            delete_report(session, project_id, report_id)
        except ReportNotFoundError:
            # Idempotent: the row is already gone (double-click on
            # the delete button, retry after a flaky connection).
            # No event — we didn't change anything.
            return
        publish_and_persist(
            session,
            build_domain_event(
                verb="report.deleted",
                project_id=project_id,
                actor_id=actor_id,
                payload={"report_id": str(report_id)},
            ),
        )
        session.commit()


@router.get("/{report_id}/export")
def export_project_report(
    project_id: uuid.UUID,
    report_id: uuid.UUID,
    export_format: ExportFormat = Query(alias="format"),
    user: AuthUser = Depends(get_current_user),
) -> Response:
    """Stream a PDF or DOCX render of the report.

    Asset-ref display names are prefetched inside the request tx —
    a rename between report save and export produces the *current*
    name, which matches how the info pages render lineage. Deleted
    refs render as "[deleted]" rather than raising, so the export
    never fails on a stale reference.
    """
    with get_session() as session:
        verify_project_access(session, project_id, user, capability="asset.read.content")
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
        )
        try:
            report = get_report(session, project_id, report_id)
        except ReportNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        lookup = build_asset_label_lookup(session, project_id, report.asset_refs or [])
        if export_format == "pdf":
            content = render_pdf(report, lookup)
        else:
            content = render_docx(report, lookup)
        filename = _safe_filename(report.title, export_format)
        return Response(
            content=content,
            media_type=_CONTENT_TYPES[export_format],
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
            },
        )


__all__ = ["router"]
