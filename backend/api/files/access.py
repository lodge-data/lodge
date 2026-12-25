"""Who may read a project file's bytes.

Project-wide ``asset.read.content`` reads every file. Without it, a member reads
a file they uploaded themselves, or one cited as media evidence on an entity
they may read: evidence follows its record. A field rep sees their own shelf
photo and their manager sees it on the record they approve, while neither gains
the project's other files or its raw tables. Every denial is the same
non-disclosing 404 a missing file gets.
"""

from __future__ import annotations

import uuid

from fastapi import HTTPException, status
from sqlmodel import Session

from backend.api.deps import (
    ProjectPolicyOperation,
    verify_project_capability,
    verify_project_export_controls,
)
from backend.core.auth.base import AuthUser
from backend.core.authz.capabilities import Capability
from backend.core.authz.resolver import ProjectAuthz
from backend.models.file_asset import FileAsset
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.entity_evidence import (
    entities_citing_media_file,
    uploaded_directly_by,
)
from backend.modules.permissions.data_access.record_admission import hidden_ids

from .common import file_or_404


def uploader_user_id(user: AuthUser) -> uuid.UUID | None:
    """The person's ``users.id`` an upload is recorded under; ``None`` for any other principal."""
    if getattr(user, "principal_kind", "user") != "user":
        return None
    try:
        return uuid.UUID(str(user.user_id))
    except (TypeError, ValueError):
        return None


def readable_file_or_404(
    session: Session, project_id: uuid.UUID, file_id: uuid.UUID, user: AuthUser
) -> FileAsset:
    """The file, with a stored blob, when ``user`` may read its bytes."""
    # Native media requests cannot send X-Tenant-Id. Bind the authorized
    # project's tenant before looking up the file under row-level security.
    authz = verify_project_capability(
        session, project_id, user, Capability.PROJECT_READ, detail="File not found"
    )
    file_asset = file_or_404(session, project_id, file_id)
    if not authz.can(Capability.ASSET_READ_CONTENT):
        own = uploaded_directly_by(session, project_id, [file_asset.id], uploader_user_id(user))
        if not own and not cited_on_readable_entity(session, file_asset, authz):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="File not found")
        # Reading an entity's content passes the project's export controls, so
        # reading its evidence does too.
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
            asset_kind="file",
            asset_id=file_asset.id,
        )
    if not file_asset.blob_key:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="File blob not available")
    return file_asset


def cited_on_readable_entity(session: Session, file_asset: FileAsset, authz: ProjectAuthz) -> bool:
    """Whether an entity citing the file as media is one the caller may read.

    The same gates an entity read applies: ``ontology.data.read`` and the
    record's own access, decided for the whole citing set at once.
    """
    if not authz.can(Capability.ONTOLOGY_DATA_READ):
        return False
    citing = entities_citing_media_file(session, file_asset)
    if not citing:
        return False
    hidden = hidden_ids(session, authz.project_id, AssetKind.ENTITY, citing)
    return any(entity_id not in hidden for entity_id in citing)


def require_citable_files(
    session: Session,
    project_id: uuid.UUID,
    file_ids: list[uuid.UUID],
    user: AuthUser,
    authz: ProjectAuthz,
) -> None:
    """Refuse citing files as an entity's evidence unless the caller may read them.

    A citation hands the file to every reader of the entity and to any agent
    that later acts on it, so the caller needs project-wide content access or
    must have uploaded every one of the files.
    """
    if not file_ids or authz.can(Capability.ASSET_READ_CONTENT):
        return
    if uploaded_directly_by(session, project_id, file_ids, uploader_user_id(user)):
        return
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Reading project files is required to attach them as evidence",
    )


__all__ = [
    "cited_on_readable_entity",
    "readable_file_or_404",
    "require_citable_files",
    "uploader_user_id",
]
