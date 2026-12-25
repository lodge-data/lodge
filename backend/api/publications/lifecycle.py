"""Publication metadata and lifecycle routes."""

from __future__ import annotations

import logging
import uuid
from typing import Any

from fastapi import APIRouter, Depends, status
from fastapi.responses import JSONResponse

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_or_404,
    get_session,
    parse_actor,
    verify_project_access,
    verify_project_capability,
    verify_project_export_controls,
)
from backend.api.publications.helpers import require_publication_visible
from backend.config import settings
from backend.core.auth.base import AuthUser
from backend.core.publishing.service import unpublish
from backend.models.publishing import PublishedDataset
from backend.modules.interop import build_dataset_jsonld

router = APIRouter()
logger = logging.getLogger(__name__)


@router.get("/publications/{publication_id}/jsonld")
def get_publication_jsonld(
    publication_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> Any:
    """Return the schema.org/Dataset JSON-LD for a publication."""
    with get_session() as session:
        row = get_or_404(session, PublishedDataset, publication_id, detail="Publication not found")
        verify_project_access(session, row.project_id, user, capability="asset.read.metadata")
        verify_project_export_controls(
            session,
            row.project_id,
            user,
            operation=ProjectPolicyOperation.PUBLICATION_READ,
        )
        require_publication_visible(row, user)
        jsonld = build_dataset_jsonld(
            publication_id=str(row.id),
            publication_label=row.label,
            publication_description=row.description,
            publication_created_at=row.created_at,
            citation_metadata=row.citation_metadata,
            base_url=settings.frontend_url or None,
        )
        return JSONResponse(content=jsonld, media_type="application/ld+json")


@router.delete("/publications/{publication_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_publication(
    publication_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> None:
    with get_session() as session:
        row = get_or_404(session, PublishedDataset, publication_id, detail="Publication not found")
        verify_project_access(session, row.project_id, user, capability="asset.read.metadata")
        verify_project_export_controls(
            session,
            row.project_id,
            user,
            operation=ProjectPolicyOperation.PUBLICATION_WRITE,
        )
        is_publisher = row.published_by == parse_actor(user)
        if not is_publisher:
            verify_project_capability(
                session,
                row.project_id,
                user,
                "publication.unpublish.any",
                detail="Publication not found",
            )
        unpublish(session, publication_id)
        session.commit()
        logger.info("Unpublished dataset %s", publication_id)
