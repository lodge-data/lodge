"""Which project files a published app's viewer may read or play.

One decision serves every hosted-app file read: the file's bytes
(``GET /projects/{project_id}/files/{file_id}/content``), a playback URL for it
(``POST /projects/{project_id}/files/{file_id}/media-url``), and every byte
range redeemed from that URL afterwards (``/api/media/{token}``), so losing
access stops playback on the next range request.

- The file must be visible in ``project`` on Main and pass ``embed`` disclosure.
- A verified Lodge member whose live project authority on ``project`` grants
  ``asset.read.content`` may read the file (never via the synthetic public-app
  viewer fallback).
- Any other viewer (anonymous link visitor, guest, or member without
  ``asset.read.content``) may read the file only when they uploaded it directly
  or it is cited as media evidence on a readable, ``embed``-admitted entity.
- The project's export controls for content reads apply to every viewer.

Every refusal is the same non-disclosing 404 a missing file gets.
"""

from __future__ import annotations

from uuid import UUID

from fastapi import HTTPException
from sqlmodel import Session

from backend.api.deps import (
    ProjectPolicyOperation,
    verify_project_capability,
    verify_project_export_controls,
)
from backend.api.files.access import cited_on_readable_entity, uploader_user_id
from backend.api.public_apps.scope import PublicAppRequest
from backend.core.auth.base import AuthUser
from backend.core.auth.confined_user import project_user_principal
from backend.core.authz.capabilities import Capability
from backend.core.authz.resolver import resolve_project_authz
from backend.models.access.view_as import AccessViewSession
from backend.models.file_asset import FileAsset
from backend.models.projects.projects import Project
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.entity_evidence import uploaded_directly_by
from backend.modules.permissions.data_access.record_admission import hidden_ids
from backend.modules.permissions.view_as.subjects import Subject
from backend.modules.public_apps.viewer_sessions import active_member

_FILE_NOT_FOUND = "File not found"


def _confined_member(
    session: Session,
    app: PublicAppRequest,
    user_id: UUID,
    project_id: UUID,
) -> AuthUser | None:
    member = active_member(session, user_id=user_id, scope=app.scope)
    if member is None:
        return None
    project_row = session.get(Project, project_id)
    if project_row is None or project_row.tenant_id != app.scope.tenant_id:
        return None
    return project_user_principal(member, project_row)


def _real_project_file_reader(
    session: Session,
    app: PublicAppRequest,
    project_id: UUID,
) -> AuthUser | None:
    """Return a confined user principal if the viewer's live authority on
    ``project_id`` grants ``asset.read.content``, bypassing the synthetic
    public-app viewer fallback."""

    principal = app.principal
    candidate: AuthUser | None
    if app.viewing is not None:
        view_row = session.get(AccessViewSession, app.viewing.view.session_id)
        if view_row is None:
            return None
        subject = Subject.of(view_row)
        if subject.kind == "user":
            if subject.subject_id is None:
                return None
            candidate = _confined_member(session, app, UUID(subject.subject_id), project_id)
        elif subject.kind == "hypothetical_member":
            candidate = principal.model_copy(update={"public_app_viewer": False})
        else:
            return None
    else:
        if principal.principal_kind != "user" or app.viewer is None or app.viewer.user_id is None:
            return None
        candidate = _confined_member(session, app, app.viewer.user_id, project_id)

    if candidate is None:
        return None
    authz = resolve_project_authz(session, project_id, candidate)
    if authz is None or not authz.can(Capability.ASSET_READ_CONTENT):
        return None
    return candidate


def admit_public_file(
    session: Session, app: PublicAppRequest, project: UUID, file_asset: FileAsset
) -> None:
    """Refuse with a 404 unless ``app``'s viewer may read ``file_asset``'s bytes."""

    if hidden_ids(session, project, AssetKind.FILE, [file_asset.id]):
        raise HTTPException(status_code=404, detail=_FILE_NOT_FOUND)

    if _real_project_file_reader(session, app, project) is None:
        app_authz = verify_project_capability(
            session, project, app.principal, Capability.PROJECT_READ, detail=_FILE_NOT_FOUND
        )
        uploader = uploader_user_id(app.principal) if app.viewing is None else None
        own = uploaded_directly_by(session, project, [file_asset.id], uploader)
        if not own and not cited_on_readable_entity(session, file_asset, app_authz):
            raise HTTPException(status_code=404, detail=_FILE_NOT_FOUND)

    verify_project_export_controls(
        session,
        project,
        app.principal,
        operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
        asset_kind="file",
        asset_id=file_asset.id,
    )


__all__ = ["admit_public_file"]
