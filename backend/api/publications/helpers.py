"""Shared publication route helpers."""

from __future__ import annotations

import uuid
from typing import Any, Optional

from fastapi import HTTPException
from sqlmodel import Session

from backend.api.deps import parse_actor, verify_project_capability
from backend.core.auth.base import AuthUser
from backend.models.assets.versions import AssetVersion
from backend.models.publishing import PinnedVersionInfo, PublishedDataset


def extract_source_kind(payload: Optional[dict[str, Any]]) -> Optional[str]:
    """Pull the per-source-type discriminator out of a stored payload."""
    if not isinstance(payload, dict):
        return None
    value = payload.get("source_kind")
    return value if isinstance(value, str) else None


def require_org_publish_capability(
    session: Session,
    project_id: uuid.UUID,
    body_visibility: str,
    user: AuthUser,
) -> None:
    if body_visibility == "org":
        verify_project_capability(
            session,
            project_id,
            user,
            "publication.org.publish",
            detail="Project not found",
        )


def require_publication_visible(row: PublishedDataset, user: AuthUser) -> None:
    if row.visibility == "personal" and row.published_by != parse_actor(user):
        raise HTTPException(status_code=404, detail="Publication not found")


def pinned_version_info(
    session: Session,
    row: PublishedDataset,
) -> PinnedVersionInfo | None:
    if row.pinned_asset_version_id is None:
        return None
    version_row = session.get(AssetVersion, row.pinned_asset_version_id)
    if version_row is None or row.source_id is None or version_row.asset_id != row.source_id:
        return None
    return PinnedVersionInfo(
        version_id=version_row.id,
        version_number=version_row.version_number,
        captured_at=version_row.created_at,
        asset_kind=version_row.asset_kind,
        label=version_row.label,
    )
