"""Reading, writing, and fetching per-asset avatar images.

Storage mirrors the tenant branding logo: bytes go to object storage under a
deterministic key, the row records the content type, and the serve URL is
computed from the asset reference rather than stored, so relocating storage
never means rewriting rows.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Optional

import sqlalchemy as sa
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import branch_scope_clause, current_project_branch_id
from backend.models.assets.avatars import (
    AVATAR_SOURCE_UPLOAD,
    AVATAR_SOURCES,
    AssetAvatar,
)
from backend.modules.assets.types import AssetKind
from backend.modules.object_storage import get_object_storage

#: Raster and vector formats a browser renders inline. Deliberately the same
#: set the branding logo accepts, so operators meet one rule.
ALLOWED_AVATAR_TYPES = frozenset(
    {
        "image/png",
        "image/jpeg",
        "image/webp",
        "image/svg+xml",
        "image/gif",
    }
)

MAX_AVATAR_BYTES = 5 * 1024 * 1024


class AvatarError(ValueError):
    """A rejected avatar. Carries an HTTP status so routes map it directly."""

    def __init__(self, message: str, status_code: int = 422) -> None:
        super().__init__(message)
        self.status_code = status_code


def avatar_object_key(
    tenant_id: Optional[uuid.UUID],
    asset_kind: str,
    asset_id: uuid.UUID,
    branch_id: Optional[uuid.UUID] = None,
) -> str:
    """Deterministic storage key. Re-uploading overwrites in place, so an
    asset never accumulates orphaned images.

    A branch's picture has its own key: an asset keeps its id on a branch, so a
    shared key let a branch upload overwrite the bytes Main serves. Main keeps
    the original key, and a row records its key, so every stored avatar stays
    readable and a promoted branch avatar keeps serving its own bytes.
    """
    scope = f"branches/{branch_id}/" if branch_id is not None else ""
    return f"asset-avatars/{tenant_id or 'shared'}/{scope}{asset_kind}/{asset_id}"


def avatar_serve_url(asset_kind: str, asset_id: uuid.UUID) -> str:
    return f"/api/assets/{asset_kind}/{asset_id}/avatar"


def validate_avatar_bytes(data: bytes, content_type: str) -> None:
    """Reject anything the browser would not render inline, or would choke on.

    Type is checked before size so a 40 MB video reports the useful error
    ("we do not take video") rather than the incidental one ("too large").
    """
    if content_type not in ALLOWED_AVATAR_TYPES:
        raise AvatarError(
            f"Unsupported image type {content_type!r}. "
            f"Allowed: {', '.join(sorted(ALLOWED_AVATAR_TYPES))}.",
            status_code=415,
        )
    if not data:
        raise AvatarError("The uploaded file is empty.", status_code=422)
    if len(data) > MAX_AVATAR_BYTES:
        raise AvatarError(f"Image exceeds the 5 MB limit ({len(data)} bytes).", status_code=413)


def get_avatar(
    session: Session,
    *,
    tenant_id: Optional[uuid.UUID],
    asset_kind: str,
    asset_id: uuid.UUID,
) -> Optional[AssetAvatar]:
    return session.exec(
        select(AssetAvatar).where(
            col(AssetAvatar.tenant_id) == tenant_id,
            col(AssetAvatar.asset_kind) == asset_kind,
            col(AssetAvatar.asset_id) == asset_id,
        )
    ).first()


def set_avatar(
    session: Session,
    *,
    tenant_id: Optional[uuid.UUID],
    project_id: Optional[uuid.UUID],
    asset_kind: str,
    asset_id: uuid.UUID,
    data: bytes,
    content_type: str,
    source: str = AVATAR_SOURCE_UPLOAD,
    source_ref: Optional[str] = None,
    created_by: Optional[uuid.UUID] = None,
) -> AssetAvatar:
    """Store the bytes and record the row, replacing any existing avatar.

    Store-first, as the branding logo does: if the row write fails the object
    is merely overwritten at the same key on the next attempt, whereas
    row-first would leave the asset pointing at bytes that do not exist yet.
    """
    if source not in AVATAR_SOURCES:
        raise AvatarError(f"Unknown avatar source {source!r}.")
    validate_avatar_bytes(data, content_type)

    key = avatar_object_key(tenant_id, asset_kind, asset_id, current_project_branch_id())
    get_object_storage().put(key, data, content_type=content_type)

    avatar = get_avatar(session, tenant_id=tenant_id, asset_kind=asset_kind, asset_id=asset_id)
    if avatar is None:
        avatar = AssetAvatar(
            tenant_id=tenant_id,
            project_id=project_id,
            asset_kind=asset_kind,
            asset_id=asset_id,
            object_key=key,
            content_type=content_type,
            size_bytes=len(data),
            source=source,
            source_ref=source_ref,
            created_by=created_by,
        )
        session.add(avatar)
    else:
        avatar.object_key = key
        avatar.content_type = content_type
        avatar.size_bytes = len(data)
        avatar.source = source
        avatar.source_ref = source_ref
        if created_by is not None:
            avatar.created_by = created_by
        session.add(avatar)
    return avatar


def delete_avatar(
    session: Session,
    *,
    tenant_id: Optional[uuid.UUID],
    asset_kind: str,
    asset_id: uuid.UUID,
) -> bool:
    """Drop the row so the asset falls back to its kind mark.

    The stored object is left in place: the key is deterministic, so the next
    upload overwrites it, and deleting here would race a serve request that
    already resolved the row.
    """
    avatar = get_avatar(session, tenant_id=tenant_id, asset_kind=asset_kind, asset_id=asset_id)
    if avatar is None:
        return False
    session.delete(avatar)
    return True


def load_avatar_map(
    session: Session,
    refs: list[tuple[str, uuid.UUID]],
    *,
    tenant_id: Optional[uuid.UUID] = None,
    foldable_members: Mapping[uuid.UUID, list[uuid.UUID]] | None = None,
) -> dict[tuple[str, uuid.UUID], str]:
    """Serve URLs for a page of assets in one round-trip.

    The workspace list renders up to a few hundred rows; resolving avatars per
    row would issue a query each. The ``tuple_((asset_kind, asset_id)) IN
    (...)`` predicate matches the pairs exactly rather than a Cartesian of
    distinct kinds by distinct ids, which would cross-read rows belonging to
    another asset kind that happens to share a UUID.
    """
    # Imported here: the ontology package imports assets while it loads.
    from backend.modules.ontology.entity_survivors import foldable_members_of

    if not refs:
        return {}
    pairs = set(refs)
    # An entity without a picture of its own shows one from a duplicate merged
    # into it. One lookup covers every entity in the page.
    members = (
        foldable_members
        if foldable_members is not None
        else foldable_members_of(
            session,
            canonical_ids=[asset_id for kind, asset_id in pairs if kind == AssetKind.ENTITY.value],
        )
    )
    lookup = pairs | {
        (AssetKind.ENTITY.value, member) for ids in members.values() for member in ids
    }
    rows = session.exec(
        select(
            AssetAvatar.asset_kind,
            AssetAvatar.asset_id,
            AssetAvatar.project_branch_id,
        ).where(
            col(AssetAvatar.tenant_id) == tenant_id,
            branch_scope_clause(AssetAvatar),
            sa.tuple_(col(AssetAvatar.asset_kind), col(AssetAvatar.asset_id)).in_(list(lookup)),
        )
    ).all()
    active_branch_id = current_project_branch_id()
    result: dict[tuple[str, uuid.UUID], str] = {}
    for kind, asset_id, branch_id in rows:
        key = (kind, asset_id)
        if key not in result or branch_id == active_branch_id:
            result[key] = avatar_serve_url(kind, asset_id)
    for survivor, ids in members.items():
        key = (AssetKind.ENTITY.value, survivor)
        if key in pairs and key not in result:
            borrowed = next(
                (
                    result[(AssetKind.ENTITY.value, member)]
                    for member in ids
                    if (AssetKind.ENTITY.value, member) in result
                ),
                None,
            )
            if borrowed is not None:
                result[key] = borrowed
    return {key: url for key, url in result.items() if key in pairs}
