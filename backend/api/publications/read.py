"""Publication read and lineage routes."""

from __future__ import annotations

import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_or_404,
    get_session,
    parse_actor,
    verify_project_access,
    verify_project_export_controls,
)
from backend.api.publications.helpers import (
    extract_source_kind,
    pinned_version_info,
    require_publication_visible,
)
from backend.core.auth.base import AuthUser
from backend.core.publishing.service import (
    count_descendants_by_parent,
    list_visible_publications,
    load_lineage,
)
from backend.models.publishing import (
    PublicationLineage,
    PublicationSourceType,
    PublishedDataset,
    PublishedDatasetDetail,
    PublishedDatasetRead,
)

router = APIRouter()


@router.get(
    "/projects/{project_id}/publications",
    response_model=list[PublishedDatasetRead],
)
def list_publications(
    project_id: uuid.UUID,
    source_type: Optional[PublicationSourceType] = Query(default=None),
    user: AuthUser = Depends(get_current_user),
) -> list[PublishedDatasetRead]:
    with get_session() as session:
        verify_project_access(session, project_id, user, capability="asset.read.metadata")
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.PUBLICATION_READ,
        )
        rows = list_visible_publications(
            session,
            project_id=project_id,
            source_type=source_type,
            user_id=parse_actor(user),
        )
        desc_counts = count_descendants_by_parent(session, [r.id for r in rows])
        out: list[PublishedDatasetRead] = []
        for row in rows:
            item = PublishedDatasetRead.model_validate(row, from_attributes=True)
            item.descendant_count = desc_counts.get(row.id, 0)
            item.source_kind = extract_source_kind(row.payload)
            out.append(item)
        return out


@router.get(
    "/publications/{publication_id}/lineage",
    response_model=PublicationLineage,
)
def get_publication_lineage(
    publication_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> PublicationLineage:
    with get_session() as session:
        try:
            current, ancestors, children, siblings = load_lineage(session, publication_id)
        except LookupError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=str(exc),
            ) from exc
        verify_project_access(session, current.project_id, user, capability="asset.read.metadata")
        verify_project_export_controls(
            session,
            current.project_id,
            user,
            operation=ProjectPolicyOperation.PUBLICATION_READ,
        )

        actor_id = parse_actor(user)

        def _visible(row: PublishedDataset) -> bool:
            return row.visibility == "org" or row.published_by == actor_id

        if not _visible(current):
            raise HTTPException(status_code=404, detail="Publication not found")

        visible_ancestors = [r for r in ancestors if _visible(r)]
        visible_children = [r for r in children if _visible(r)]
        visible_siblings = [r for r in siblings if _visible(r)]

        all_rows = [current, *visible_ancestors, *visible_children, *visible_siblings]
        desc_counts = count_descendants_by_parent(session, [r.id for r in all_rows])

        def _to_read(row: PublishedDataset) -> PublishedDatasetRead:
            item = PublishedDatasetRead.model_validate(row, from_attributes=True)
            item.descendant_count = desc_counts.get(row.id, 0)
            item.source_kind = extract_source_kind(row.payload)
            return item

        return PublicationLineage(
            current=_to_read(current),
            ancestors=[_to_read(r) for r in visible_ancestors],
            children=[_to_read(r) for r in visible_children],
            siblings=[_to_read(r) for r in visible_siblings],
        )


@router.get(
    "/publications/{publication_id}",
    response_model=PublishedDatasetDetail,
)
def get_publication(
    publication_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> PublishedDatasetDetail:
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
        detail = PublishedDatasetDetail.model_validate(row, from_attributes=True)
        detail.descendant_count = count_descendants_by_parent(session, [row.id]).get(row.id, 0)
        detail.source_kind = extract_source_kind(row.payload)
        detail.pinned_version = pinned_version_info(session, row)
        return detail
