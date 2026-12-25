"""Asset collection endpoints.

Server-backed shareable saved views for the project workspace gallery.
A collection is a name + optional description/color + a JSONB blob
capturing the gallery filter / sort / group-by state at save time. The
frontend hydrates the gallery from the blob when the user picks a
collection from the menu.

Visibility:
    * ``"private"`` — only the creator sees it.
    * ``"project"`` — every project member sees it. Default.

Routes scoped under ``/projects/{project_id}/collections``. Any caller
holding ``asset.read.metadata`` may save a view and change or archive
their own; changing another member's view needs ``asset.write.content``.
Every denial is a 404 (existence-hiding).
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.exc import IntegrityError
from sqlmodel import col, or_, select

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    parse_actor,
    verify_project_access,
    verify_project_capability,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.core.auth.base import AuthUser
from backend.models.assets.collections import (
    VISIBILITY_PRIVATE,
    VISIBILITY_PROJECT,
    AssetCollection,
    AssetCollectionCreate,
    AssetCollectionRead,
    AssetCollectionUpdate,
)
from backend.models.base import utcnow

project_router = APIRouter(prefix="/projects/{project_id}/collections", tags=["collections"])


def _serialize(collection: AssetCollection) -> AssetCollectionRead:
    return AssetCollectionRead.model_validate(collection)


def _collection_or_404(
    session,
    project_id: uuid.UUID,
    collection_id: uuid.UUID,
    actor_id: uuid.UUID,
) -> AssetCollection:
    """Look up a collection, enforcing per-project scope and the
    private-visibility rule that hides another user's private rows."""
    collection = session.get(AssetCollection, collection_id)
    if collection is None or collection.project_id != project_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Collection not found")
    if collection.visibility == VISIBILITY_PRIVATE and collection.created_by != actor_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Collection not found")
    return collection


@project_router.post(
    "",
    response_model=AssetCollectionRead,
    status_code=status.HTTP_201_CREATED,
)
def create_collection(
    project_id: uuid.UUID,
    body: AssetCollectionCreate,
    user: AuthUser = Depends(get_current_user),
) -> AssetCollectionRead:
    """Create a new collection in the project."""
    with get_session() as session:
        project = verify_project_access(session, project_id, user, capability="asset.read.metadata")
        verify_project_irb_active(
            session,
            project_id,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        actor_id = parse_actor(user)
        collection = AssetCollection(
            project_id=project_id,
            tenant_id=getattr(project, "tenant_id", None),
            name=body.name,
            description=body.description,
            color=body.color,
            filter_state=body.filter_state,
            visibility=body.visibility,
            created_by=actor_id,
        )
        session.add(collection)
        try:
            session.flush()
        except IntegrityError:
            session.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="A collection with that name already exists",
            ) from None
        session.commit()
        session.refresh(collection)
        return _serialize(collection)


@project_router.get("", response_model=list[AssetCollectionRead])
def list_collections(
    project_id: uuid.UUID,
    include_archived: bool = Query(default=False),
    user: AuthUser = Depends(get_current_user),
) -> list[AssetCollectionRead]:
    """List collections visible to the caller — every project-visible
    collection plus the caller's own private ones, ordered by name."""
    with get_session() as session:
        verify_project_access(session, project_id, user, capability="asset.read.metadata")
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )
        actor_id = parse_actor(user)
        statement = select(AssetCollection).where(AssetCollection.project_id == project_id)
        statement = statement.where(
            or_(
                AssetCollection.visibility == VISIBILITY_PROJECT,
                col(AssetCollection.created_by) == actor_id,
            )
        )
        if not include_archived:
            statement = statement.where(col(AssetCollection.archived_at).is_(None))
        statement = statement.order_by(col(AssetCollection.name), col(AssetCollection.created_at))
        rows = session.scalars(statement).all()
        return [_serialize(row) for row in rows]


@project_router.get("/{collection_id}", response_model=AssetCollectionRead)
def get_collection(
    project_id: uuid.UUID,
    collection_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> AssetCollectionRead:
    with get_session() as session:
        verify_project_access(session, project_id, user, capability="asset.read.metadata")
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )
        actor_id = parse_actor(user)
        collection = _collection_or_404(session, project_id, collection_id, actor_id)
        return _serialize(collection)


@project_router.patch("/{collection_id}", response_model=AssetCollectionRead)
def update_collection(
    project_id: uuid.UUID,
    collection_id: uuid.UUID,
    body: AssetCollectionUpdate,
    user: AuthUser = Depends(get_current_user),
) -> AssetCollectionRead:
    """Patch a collection. The creator may always change their own view.
    Changing another member's project-visible view needs
    ``asset.write.content``, the capability tag edits also require."""
    with get_session() as session:
        verify_project_access(session, project_id, user, capability="asset.read.metadata")
        verify_project_irb_active(
            session,
            project_id,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        actor_id = parse_actor(user)
        collection = _collection_or_404(session, project_id, collection_id, actor_id)
        if collection.created_by != actor_id:
            # Someone else's shared view changes what every member sees.
            verify_project_capability(
                session, project_id, user, "asset.write.content", detail="Collection not found"
            )
        data = body.model_dump(exclude_unset=True)
        for key in ("name", "description", "color", "filter_state", "visibility"):
            if key in data:
                setattr(collection, key, data[key])
        session.add(collection)
        try:
            session.flush()
        except IntegrityError:
            session.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="A collection with that name already exists",
            ) from None
        session.commit()
        session.refresh(collection)
        return _serialize(collection)


@project_router.delete("/{collection_id}", status_code=status.HTTP_204_NO_CONTENT)
def archive_collection(
    project_id: uuid.UUID,
    collection_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> None:
    """Soft-archive a collection. Mirrors the workspace-archive pattern:
    archived rows are hidden from the default list but reappear with
    ``include_archived=true``."""
    with get_session() as session:
        verify_project_access(session, project_id, user, capability="asset.read.metadata")
        verify_project_irb_active(
            session,
            project_id,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        actor_id = parse_actor(user)
        collection = _collection_or_404(session, project_id, collection_id, actor_id)
        if collection.created_by != actor_id:
            verify_project_capability(
                session, project_id, user, "asset.write.content", detail="Collection not found"
            )
        if collection.archived_at is not None:
            return
        collection.archived_at = utcnow()
        session.add(collection)
        session.commit()
