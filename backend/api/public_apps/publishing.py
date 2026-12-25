"""Publish a saved Main revision after checking app, data and integration access."""

from __future__ import annotations

import uuid
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field
from sqlmodel import Session

from backend.api.auth import get_current_user
from backend.api.auth.tenant_capabilities import (
    has_tenant_capability,
    require_project_confined_tenant_capability,
)
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    parse_actor,
    verify_asset_capability,
    verify_project_capability,
    verify_project_export_controls,
)
from backend.api.public_apps.access_settings import PublicAppAccessUpdate, apply_access_update
from backend.api.public_apps.publication_eligibility import require_anonymous_source
from backend.api.public_apps.publication_evidence import (
    PublicAppEvidenceDocumentsUpdate,
    apply_evidence_documents,
)
from backend.api.public_apps.publication_read import (
    PublicAppPublicationState,
    publication_read,
)
from backend.api.public_apps.publication_sources import (
    PublicAppSourcesUpdate,
    apply_sources,
)
from backend.core.auth.base import AuthUser
from backend.core.authz.resolver import has_capability
from backend.core.ontology.branch_scope import current_project_branch_id, visible_scoped_row_or_none
from backend.core.ontology.branch_visibility import is_main_owned
from backend.core.ops.audit_log import record_event
from backend.models.workspaces.app import AppWorkspace
from backend.models.workspaces.app_publications import PublicAppPublication
from backend.modules.analytics import events as analytics_events
from backend.modules.app_workspaces.locking import lock_visible_app_workspace
from backend.modules.app_workspaces.writeback import warnings_of, workspace_review
from backend.modules.assets import AssetKind
from backend.modules.compliance.policy import (
    PublicReleaseForbiddenError,
    assert_project_publicly_releasable,
)
from backend.modules.public_apps import (
    MAX_BUNDLE_BYTES,
    InvalidPublicAppContent,
    PublicationConflict,
    audit_prefix,
    live_publication,
    publication_link_token,
    publish_app,
    published_app_id,
    revoke_publication,
    validate_content,
)
from backend.modules.public_apps.access import (
    ACCESS_LINK,
    ACCESS_ORGANIZATION,
    AccessOwner,
    access_policy,
)
from backend.modules.public_apps.content import THEME_FIELD_DESCRIPTION
from backend.modules.public_apps.evidence_documents import MAX_EVIDENCE_DOCUMENTS
from backend.modules.public_apps.sources import MAX_SOURCE_PROJECTS, hosted_owner
from backend.modules.public_apps.tiles import InvalidTileManifest
from backend.workers.public_app_read_warm import enqueue_warm

router = APIRouter(prefix="/app-workspaces", tags=["app-workspaces"])

PUBLISH_TENANT_CAPABILITY = "tenant.integration.manage"


class PublicAppPublishSelection(BaseModel):
    """What a publish declares besides the compiled bundle, shared by every publish route."""

    model_config = {"extra": "forbid"}

    source_project_ids: Optional[list[uuid.UUID]] = Field(
        default=None,
        max_length=MAX_SOURCE_PROJECTS,
        description=(
            "The other projects the app reads, as the complete list. Omitted, they are left "
            "as they are. Each must be a project the publisher reads and stays pending until "
            "its owners approve it."
        ),
    )
    evidence_document_ids: Optional[list[uuid.UUID]] = Field(
        default=None,
        max_length=MAX_EVIDENCE_DOCUMENTS,
        description=(
            "The documents the app releases to its viewers as evidence, as the complete list. "
            "Omitted, they are left as they are. Each must be a document the publisher reads "
            "in a project the app reads."
        ),
    )


class PublicAppPublishRequest(PublicAppPublishSelection):
    """A compiled app revision, as the workspace compiler produced it."""

    revision: int = Field(ge=1)
    javascript: str = Field(min_length=1, max_length=MAX_BUNDLE_BYTES)
    css: str = Field(default="", max_length=MAX_BUNDLE_BYTES)
    theme: dict[str, Any] = Field(description=THEME_FIELD_DESCRIPTION)


def _workspace_or_404(session: Any, workspace_id: uuid.UUID) -> AppWorkspace:
    row = visible_scoped_row_or_none(session, AppWorkspace, workspace_id)
    if row is None or row.archived_at is not None:
        raise HTTPException(status_code=404, detail="App workspace not found")
    return row


def _has_publishing_tenant_capability(
    request: Request, user: AuthUser, tenant_id: uuid.UUID | None
) -> bool:
    """Check tenant authority only after the caller's project has been confined."""
    if user.granted_project_ids is None:
        return has_tenant_capability(user, PUBLISH_TENANT_CAPABILITY, tenant_id=tenant_id)
    try:
        require_project_confined_tenant_capability(PUBLISH_TENANT_CAPABILITY)(request, user)
    except HTTPException:
        return False
    return True


def _publishing_on_main(session: Any, workspace: AppWorkspace) -> bool:
    """Public apps serve Main, so only Main's app can manage its publication."""
    return current_project_branch_id() is None and is_main_owned(workspace, session)


def _can_manage(session: Any, workspace: AppWorkspace, user: AuthUser, request: Request) -> bool:
    # A branch reads its Main app's publication without its link or
    # manager-only lists.
    if not _publishing_on_main(session, workspace):
        return False
    try:
        verify_asset_capability(
            session,
            project_id=workspace.project_id,
            asset_kind=AssetKind.APP_WORKSPACE,
            asset_id=workspace.id,
            user=user,
            required_capability="app.write",
            detail="App workspace not found",
        )
    except HTTPException:
        return False
    return has_capability(
        session, workspace.project_id, user, "ontology.data.read"
    ) and _has_publishing_tenant_capability(request, user, workspace.tenant_id)


def _require_manage(
    session: Any, workspace: AppWorkspace, user: AuthUser, request: Request
) -> uuid.UUID:
    verify_asset_capability(
        session,
        project_id=workspace.project_id,
        asset_kind=AssetKind.APP_WORKSPACE,
        asset_id=workspace.id,
        user=user,
        required_capability="app.write",
        detail="App workspace not found",
    )
    verify_project_capability(
        session, workspace.project_id, user, "ontology.data.read", detail="App workspace not found"
    )
    # The project already confined the tenant to the caller's.
    if not _has_publishing_tenant_capability(request, user, workspace.tenant_id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Publishing an app requires the {PUBLISH_TENANT_CAPABILITY} capability",
        )
    verify_project_export_controls(
        session,
        workspace.project_id,
        user,
        operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
    )
    if not _publishing_on_main(session, workspace):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Public apps serve Main. Publish the app from Main.",
        )
    return parse_actor(user)


def _record_default_audience(
    session: Session,
    request: Request,
    *,
    user: AuthUser,
    actor_id: uuid.UUID,
    owner: AccessOwner,
    row: PublicAppPublication,
) -> None:
    """Store the organization default as the app's explicit, audited policy.

    Reading no policy as organization-only is new: code from before it, still
    serving during a rolling deploy or back after a rollback, reads no policy
    as anyone with the link. A published app therefore always has a row.
    """

    apply_access_update(
        session,
        request,
        user=user,
        actor_id=actor_id,
        owner=owner,
        body=PublicAppAccessUpdate(mode=ACCESS_ORGANIZATION),
        target_type=AssetKind.APP_WORKSPACE.value,
        target_id=str(row.app_workspace_id),
        audit_details={"publication_id": str(row.id), "chosen_by": "publish_default"},
    )


def _audit(
    session: Any,
    request: Request,
    *,
    user: AuthUser,
    event_type: str,
    row: PublicAppPublication,
    details: dict[str, Any] | None = None,
) -> None:
    token = publication_link_token(row)
    record_event(
        session=session,
        event_type=event_type,
        actor=user,
        target_type=AssetKind.APP_WORKSPACE.value,
        target_id=str(row.app_workspace_id),
        ip_address=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
        details={
            **({"api_key_id": str(user.api_key_id)} if user.api_key_id else {}),
            "publication_id": str(row.id),
            "project_id": str(row.project_id),
            "revision": row.revision,
            "bundle_sha256": row.bundle_sha256,
            "token_prefix": audit_prefix(token) if token else None,
            **(details or {}),
        },
        required=True,
    )


@router.get("/{workspace_id}/publication", response_model=PublicAppPublicationState)
def get_publication(
    workspace_id: uuid.UUID,
    request: Request,
    user: AuthUser = Depends(get_current_user),
) -> PublicAppPublicationState:
    """Whether the app is public, at which revision, and its link for its managers."""

    with get_session() as session:
        workspace = _workspace_or_404(session, workspace_id)
        verify_asset_capability(
            session,
            project_id=workspace.project_id,
            asset_kind=AssetKind.APP_WORKSPACE,
            asset_id=workspace.id,
            user=user,
            required_capability="app.read",
            detail="App workspace not found",
        )
        can_manage = _can_manage(session, workspace, user, request)
        # On a branch this is the publication of the Main app the copy is a
        # branch of, so the preview reads that app's approved sources.
        row = live_publication(session, published_app_id(session, workspace))
        review = workspace_review(session, workspace, user) if can_manage else None
        return PublicAppPublicationState(
            publication=publication_read(session, row, user, with_token=can_manage)
            if row is not None
            else None,
            can_manage=can_manage,
            writeback_warnings=warnings_of(review),
            writeback_review=review,
        )


@router.post("/{workspace_id}/publication", response_model=PublicAppPublicationState)
def publish_publication(
    workspace_id: uuid.UUID,
    body: PublicAppPublishRequest,
    request: Request,
    user: AuthUser = Depends(get_current_user),
) -> PublicAppPublicationState:
    """Publish this revision of the app, or republish it under its existing link.

    A plain function, so FastAPI runs it on the threadpool: hashing and
    compressing up to 20 MB must not hold the event loop.
    """

    with get_session() as session:
        workspace = _workspace_or_404(session, workspace_id)
        locked_workspace = lock_visible_app_workspace(session, workspace.id)
        if locked_workspace is None:
            raise HTTPException(status_code=404, detail="App workspace not found")
        workspace = locked_workspace
        actor_id = _require_manage(session, workspace, user, request)
        owner = AccessOwner(
            tenant_id=workspace.tenant_id,
            project_id=workspace.project_id,
            app_workspace_id=workspace.id,
        )
        access = access_policy(session, owner)
        if access is not None and access.mode == ACCESS_LINK:
            require_anonymous_source(workspace)
        if access is None and workspace.tenant_id is None:
            # The organization default needs an organization; published
            # without one the app would answer no one.
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    "This app does not belong to an organization, so choose who can open "
                    "it before publishing."
                ),
            )
        try:
            assert_project_publicly_releasable(session, workspace.project_id)
        except PublicReleaseForbiddenError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="This project's data may not be released publicly.",
            ) from exc
        try:
            content = validate_content(javascript=body.javascript, css=body.css, theme=body.theme)
            row, created = publish_app(
                session,
                workspace=workspace,
                revision=body.revision,
                content=content,
                actor_id=actor_id,
            )
        except (InvalidPublicAppContent, InvalidTileManifest) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except PublicationConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        if access is None:
            _record_default_audience(
                session, request, user=user, actor_id=actor_id, owner=owner, row=row
            )
        if body.source_project_ids is not None:
            apply_sources(
                session,
                request,
                user=user,
                actor_id=actor_id,
                owner=hosted_owner(row),
                target_id=str(row.app_workspace_id),
                requested=body.source_project_ids,
            )
        if body.evidence_document_ids is not None:
            # After the sources: a document of a source project needs that source.
            apply_evidence_documents(
                session,
                request,
                user=user,
                actor_id=actor_id,
                owner=hosted_owner(row),
                target_id=str(row.app_workspace_id),
                requested=body.evidence_document_ids,
            )
        _audit(
            session,
            request,
            user=user,
            event_type="public_app.published" if created else "public_app.republished",
            row=row,
        )
        analytics_events.app_published(
            tenant_id=workspace.tenant_id,
            project_id=workspace.project_id,
            app_workspace_id=workspace.id,
            user_id=actor_id,
            session=session,
        )
        review = workspace_review(session, workspace, user)
        session.commit()
        session.refresh(row)
        # The new revision is a new cache identity: compute its viewers' recent
        # reads now, so the first load after publishing is served from the cache.
        enqueue_warm(row.id)
        return PublicAppPublicationState(
            publication=publication_read(session, row, user, with_token=True),
            can_manage=True,
            writeback_warnings=warnings_of(review),
            writeback_review=review,
        )


@router.put("/{workspace_id}/publication/sources", response_model=PublicAppPublicationState)
def update_publication_sources(
    workspace_id: uuid.UUID,
    body: PublicAppSourcesUpdate,
    request: Request,
    user: AuthUser = Depends(get_current_user),
) -> PublicAppPublicationState:
    """Set the other projects the published app reads, without republishing it.

    Adding a project needs ``project.read`` on it, and it reads nothing until its
    owners approve the request. Removing one takes effect on the next request.
    """

    with get_session() as session:
        workspace = _workspace_or_404(session, workspace_id)
        actor_id = _require_manage(session, workspace, user, request)
        row = live_publication(session, workspace.id, for_update=True)
        if row is None:
            raise HTTPException(status_code=404, detail="The app is not published")
        apply_sources(
            session,
            request,
            user=user,
            actor_id=actor_id,
            owner=hosted_owner(row),
            target_id=str(row.app_workspace_id),
            requested=body.source_project_ids,
        )
        session.commit()
        session.refresh(row)
        # The approved sources are part of each cached read's identity.
        enqueue_warm(row.id)
        return PublicAppPublicationState(
            publication=publication_read(session, row, user, with_token=True), can_manage=True
        )


@router.put(
    "/{workspace_id}/publication/evidence-documents",
    response_model=PublicAppPublicationState,
)
def update_publication_evidence_documents(
    workspace_id: uuid.UUID,
    body: PublicAppEvidenceDocumentsUpdate,
    request: Request,
    user: AuthUser = Depends(get_current_user),
) -> PublicAppPublicationState:
    """Set the documents the published app releases to its viewers, without republishing.

    Each one needs ``asset.read.content`` on its project, which must be the app's
    project or a source project the app reads now. Its viewers then read its
    pages and the quotes cited from it, never its original file. Withdrawing one
    takes effect on the next request.
    """

    with get_session() as session:
        workspace = _workspace_or_404(session, workspace_id)
        actor_id = _require_manage(session, workspace, user, request)
        row = live_publication(session, workspace.id, for_update=True)
        if row is None:
            raise HTTPException(status_code=404, detail="The app is not published")
        apply_evidence_documents(
            session,
            request,
            user=user,
            actor_id=actor_id,
            owner=hosted_owner(row),
            target_id=str(row.app_workspace_id),
            requested=body.evidence_document_ids,
        )
        session.commit()
        session.refresh(row)
        return PublicAppPublicationState(
            publication=publication_read(session, row, user, with_token=True), can_manage=True
        )


@router.delete(
    "/{workspace_id}/publication",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
)
def revoke_public_app(
    workspace_id: uuid.UUID,
    request: Request,
    user: AuthUser = Depends(get_current_user),
) -> Response:
    """Stop serving the app publicly. Every public route of its link becomes a 404."""

    with get_session() as session:
        workspace = _workspace_or_404(session, workspace_id)
        actor_id = _require_manage(session, workspace, user, request)
        row = revoke_publication(session, app_workspace_id=workspace.id, actor_id=actor_id)
        if row is None:
            raise HTTPException(status_code=404, detail="The app is not published")
        _audit(session, request, user=user, event_type="public_app.revoked", row=row)
        session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


__all__ = ["router"]
