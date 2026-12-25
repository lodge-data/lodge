"""Publication create route."""

from __future__ import annotations

import logging
import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    parse_actor,
    verify_asset_capability,
    verify_project_export_controls,
)
from backend.api.publications.helpers import extract_source_kind, require_org_publish_capability
from backend.core.auth.base import AuthUser
from backend.core.publishing.service import (
    PayloadTooLargeError,
    publish,
    resolve_source_kind,
)
from backend.models.communications.conversations import Conversation
from backend.models.publishing import PublishedDatasetCreate, PublishedDatasetRead
from backend.modules.permissions.data_access.export_admission import require_source_export

router = APIRouter()
logger = logging.getLogger(__name__)


def _audit_publication_dlp_scan(session, *, row, body, user: AuthUser) -> None:
    from backend.config import settings as dlp_settings
    from backend.core.ops.audit_log import record_event
    from backend.modules.compliance.dlp import (
        SURFACE_PUBLICATION,
        scan_payload,
    )

    if not dlp_settings.dlp_scan_enabled:
        record_event(
            session=session,
            event_type="dlp.scan_disabled",
            actor=user,
            outcome="success",
            target_type=SURFACE_PUBLICATION,
            target_id=str(row.id),
            details={
                "dlp_scan_enabled": False,
                "source_type": body.source_type,
                "source_id": str(body.source_id),
            },
            required=True,
        )
        session.commit()
        return

    dlp_result = scan_payload(row.payload)
    if dlp_result.truncated and not dlp_result.has_findings:
        from backend.modules.compliance.dlp import DlpScanResult

        dlp_result = DlpScanResult(
            findings={"TRUNCATED_INCOMPLETE_SCAN": 1},
            scanned_bytes=dlp_result.scanned_bytes,
            truncated=True,
        )
    if dlp_result.has_findings and dlp_settings.dlp_block_on_findings:
        session.delete(row)
        session.flush()
        record_event(
            session=session,
            event_type="dlp.scan",
            actor=user,
            outcome="failure",
            target_type=SURFACE_PUBLICATION,
            target_id=str(body.source_id),
            details={
                **dlp_result.to_dict(),
                "blocked": True,
                "source_type": body.source_type,
                "source_id": str(body.source_id),
            },
            required=True,
        )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"DLP block: {dlp_result.total_count} sensitive pattern(s) detected across "
                f"{len(dlp_result.findings)} category(ies). De-identify the source before "
                "publishing."
            ),
        )

    record_event(
        session=session,
        event_type="dlp.scan",
        actor=user,
        outcome=("failure" if dlp_result.has_findings else "success"),
        target_type=SURFACE_PUBLICATION,
        target_id=str(row.id),
        details=dlp_result.to_dict(),
        required=True,
    )
    session.commit()


@router.post(
    "/projects/{project_id}/publications",
    response_model=PublishedDatasetRead,
    status_code=status.HTTP_201_CREATED,
)
def create_publication(
    project_id: uuid.UUID,
    body: PublishedDatasetCreate,
    user: AuthUser = Depends(get_current_user),
) -> PublishedDatasetRead:
    with get_session() as session:
        source_kind = resolve_source_kind(session, body.source_type, body.source_id)
        if source_kind is None:
            raise HTTPException(status_code=404, detail="Publication source not found")
        verify_asset_capability(
            session,
            project_id=project_id,
            asset_kind=source_kind,
            asset_id=body.source_id,
            user=user,
            required_capability="publication.create",
            detail="Publication source not found",
        )
        # A publication carries a snapshot of the source's content to readers
        # outside its access rules, so publishing requires export on the source.
        require_source_export(session, project_id, source_kind, body.source_id)
        require_org_publish_capability(
            session,
            project_id,
            body.visibility,
            user,
        )
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.PUBLICATION_WRITE,
        )

        parent_id: Optional[uuid.UUID] = None
        if body.from_conversation_id is not None:
            conv = session.get(Conversation, body.from_conversation_id)
            if conv is None or conv.user_id != parse_actor(user):
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Conversation not found",
                )
            parent_id = conv.seeded_from_artifact_id

        try:
            row = publish(
                session,
                project_id=project_id,
                source_type=body.source_type,
                source_id=body.source_id,
                user_id=parse_actor(user),
                visibility=body.visibility,
                label=body.label,
                description=body.description,
                parent_publication_id=parent_id,
                actor=user,
            )
        except LookupError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=str(exc),
            ) from exc
        except PayloadTooLargeError as exc:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail=str(exc),
            ) from exc
        _audit_publication_dlp_scan(session, row=row, body=body, user=user)
        session.refresh(row)
        logger.info(
            "Published dataset %s (source_type=%s, source_id=%s, visibility=%s)",
            row.id,
            row.source_type,
            row.source_id,
            row.visibility,
        )
        item = PublishedDatasetRead.model_validate(row, from_attributes=True)
        item.source_kind = extract_source_kind(row.payload)
        return item
