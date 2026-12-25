"""Tag CRUD endpoints.

Routes are scoped under ``/projects/{project_id}/tags`` for list + create
and ``/tags/{tag_id}`` for delete. Access follows the existing
owner-or-admin rule enforced by ``verify_project_access``; a caller
without access receives a 404 (see that helper for the
existence-hiding rationale).

Tags are polymorphic via ``(asset_kind, asset_id)`` — the write schema
restricts ``asset_kind`` to the canonical :class:`AssetKind` enum.
"""

from __future__ import annotations

import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlmodel import col, select

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    parse_actor,
    verify_asset_capability,
    verify_project_access,
    verify_project_export_controls,
)
from backend.api.tags.individual import tag_router as individual_tag_router
from backend.api.tags.label_bulk import project_router as label_bulk_router
from backend.api.tags.label_query import project_router as label_query_router
from backend.core.auth.base import AuthUser
from backend.models.assets.tags import (
    AssetTag,
    AssetTagCreate,
    AssetTagRead,
)
from backend.modules.assets import AssetKind
from backend.modules.assets.entity_merge_targets import (
    answering_asset_ids,
    require_member_writes,
    shown_per_key,
)
from backend.modules.events.bus import build_domain_event, publish_and_persist

project_router = APIRouter(prefix="/projects/{project_id}/tags", tags=["tags"])
tag_router = APIRouter(prefix="/tags", tags=["tags"])


@project_router.post(
    "",
    response_model=AssetTagRead,
    status_code=status.HTTP_201_CREATED,
)
def create_tag(
    project_id: uuid.UUID,
    body: AssetTagCreate,
    user: AuthUser = Depends(get_current_user),
) -> AssetTagRead:
    """Attach a label to one asset in the given project."""
    with get_session() as session:
        verify_asset_capability(
            session,
            project_id=project_id,
            asset_kind=body.asset_kind,
            asset_id=body.asset_id,
            user=user,
            required_capability="asset.write.content",
        )
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        actor_id = parse_actor(user)
        # A branch sees Main's tags beside its own: a label Main already put
        # on the asset is on it here too (the unique key only spans one owner).
        inherited = session.scalars(
            select(AssetTag.id)
            .where(col(AssetTag.project_id) == project_id)
            .where(col(AssetTag.asset_kind) == body.asset_kind.value)
            .where(col(AssetTag.asset_id) == body.asset_id)
            .where(col(AssetTag.label) == body.label)
        ).first()
        if inherited is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This label is already on this asset",
            )
        # Color belongs to the label (recolor updates every row of it), so a
        # tag added without one takes the color the label already wears.
        color = body.color
        if color is None:
            color = session.scalars(
                select(func.min(AssetTag.color))
                .where(col(AssetTag.project_id) == project_id)
                .where(col(AssetTag.label) == body.label)
            ).first()
        tag = AssetTag(
            project_id=project_id,
            asset_kind=body.asset_kind.value,
            asset_id=body.asset_id,
            label=body.label,
            color=color,
            created_by=actor_id,
        )
        session.add(tag)
        try:
            session.flush()
        except IntegrityError:
            session.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This label is already on this asset",
            ) from None
        publish_and_persist(
            session,
            build_domain_event(
                verb="asset.tag.added",
                actor_id=actor_id,
                project_id=project_id,
                asset_kind=body.asset_kind.value,
                asset_id=body.asset_id,
                payload={"label": body.label, "color": color},
            ),
        )
        session.commit()
        session.refresh(tag)
        return AssetTagRead.model_validate(tag)


@project_router.get("", response_model=list[AssetTagRead])
def list_project_tags(
    project_id: uuid.UUID,
    asset_kind: Optional[AssetKind] = Query(default=None),
    asset_id: Optional[uuid.UUID] = Query(default=None),
    limit: int = Query(default=200, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    user: AuthUser = Depends(get_current_user),
) -> list[AssetTagRead]:
    """List tags in a project. Optional asset filter narrows to one asset.

    Default cap of 200 rows protects against unbounded responses when
    a project accumulates many tags; callers needing more paginate.

    An entity's tags include those stored on the duplicates merged into it
    (one row per label, the entity's own first), so a merge never hides a
    tag written on the duplicate. Writers act on the id they are given.
    """
    with get_session() as session:
        verify_project_access(session, project_id, user, capability="asset.read.metadata")
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )
        stmt = select(AssetTag).where(AssetTag.project_id == project_id)
        if asset_kind is not None:
            stmt = stmt.where(AssetTag.asset_kind == asset_kind.value)
        answering = (
            answering_asset_ids(session, asset_kind=asset_kind, asset_id=asset_id)
            if asset_kind is not None and asset_id is not None
            else None
        )
        if answering is not None and len(answering) > 1:
            rows = session.scalars(
                stmt.where(col(AssetTag.asset_id).in_(answering)).order_by(
                    col(AssetTag.label).asc()
                )
            ).all()
            by_label = shown_per_key(rows, answering, key=lambda tag: tag.label)
            ordered = sorted(by_label.values(), key=lambda tag: tag.label)
            return [AssetTagRead.model_validate(r) for r in ordered[offset : offset + limit]]
        if asset_id is not None:
            stmt = stmt.where(AssetTag.asset_id == asset_id)
        stmt = stmt.order_by(col(AssetTag.label).asc()).limit(limit).offset(offset)
        rows = session.scalars(stmt).all()
        return [AssetTagRead.model_validate(r) for r in rows]


project_router.include_router(label_query_router)
project_router.include_router(label_bulk_router)
tag_router.include_router(individual_tag_router)


@project_router.delete("", status_code=status.HTTP_204_NO_CONTENT)
def delete_tag_by_label(
    project_id: uuid.UUID,
    asset_kind: AssetKind,
    asset_id: uuid.UUID,
    label: str,
    user: AuthUser = Depends(get_current_user),
) -> None:
    """Remove one tag by ``(asset_kind, asset_id, label)`` — the workspace
    UI's single-shot delete path. Collapses what was previously a
    lookup-then-delete round-trip into one request and eliminates the
    race where a freshly re-added label could be accidentally removed.
    Returns 204 whether or not the label was actually present — delete
    is idempotent from the client's perspective.
    """
    with get_session() as session:
        verify_asset_capability(
            session,
            project_id=project_id,
            asset_kind=asset_kind,
            asset_id=asset_id,
            user=user,
            required_capability="asset.write.content",
        )
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        # The label may be shown from a duplicate merged into this entity;
        # removing it removes it wherever the reader saw it.
        answering = answering_asset_ids(session, asset_kind=asset_kind, asset_id=asset_id)
        stmt = (
            select(AssetTag)
            .where(AssetTag.project_id == project_id)
            .where(AssetTag.asset_kind == asset_kind.value)
            .where(col(AssetTag.asset_id).in_(answering))
            .where(AssetTag.label == label)
        )
        tags = session.scalars(stmt).all()
        require_member_writes(
            session,
            project_id=project_id,
            asset_kind=asset_kind,
            asset_id=asset_id,
            held_by=[tag.asset_id for tag in tags],
        )
        for tag in tags:
            session.delete(tag)
            publish_and_persist(
                session,
                build_domain_event(
                    verb="asset.tag.removed",
                    actor_id=parse_actor(user),
                    project_id=project_id,
                    asset_kind=asset_kind.value,
                    asset_id=tag.asset_id,
                    payload={"label": label},
                ),
            )
        if tags:
            session.commit()
