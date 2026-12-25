"""Register, change and revoke a project's external apps (Apps & API access).

An external app is a frontend the owner builds on the Lodge SDKs. Registering
one releases the project's data the way publishing an app does, so every route
here that changes something takes the capabilities publishing takes, at the
project: ``app.write`` and ``ontology.data.read`` on the project,
``tenant.integration.manage`` on its tenant, its export controls, Main, and a
project that may be released publicly. Each change is audited.

Sign-in is the default: an app is created with the access settings it is sent,
and anonymous access needs ``acknowledge_anonymous``.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    parse_actor,
    verify_project_capability,
    verify_project_export_controls,
)
from backend.api.public_apps.access_settings import (
    PublicAppAccessRead,
    PublicAppAccessTest,
    PublicAppAccessTestResult,
    PublicAppAccessUpdate,
    SecretSafeRoute,
    access_read,
    apply_access_update,
    run_access_test,
)
from backend.api.public_apps.publication_evidence import (
    PublicAppEvidenceDocumentRead,
    apply_evidence_documents,
    evidence_reads,
)
from backend.api.public_apps.publication_sources import (
    PublicAppSourceRead,
    apply_sources,
    source_reads,
)
from backend.api.public_apps.publishing import (
    PUBLISH_TENANT_CAPABILITY,
    _has_publishing_tenant_capability,
)
from backend.core.auth.base import AuthUser
from backend.core.authz.resolver import has_capability
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ops.audit_log import record_event
from backend.models.projects.projects import Project
from backend.models.tables.source_writeback_review import WritebackReview
from backend.models.workspaces.public_app_access import ExternalApp
from backend.modules.app_workspaces.writeback import app_review, warnings_of
from backend.modules.compliance.policy import (
    PublicReleaseForbiddenError,
    assert_project_publicly_releasable,
)
from backend.modules.public_apps.access import AccessOwner, access_policy
from backend.modules.public_apps.access_values import InvalidPublicAppAccess
from backend.modules.public_apps.evidence_documents import MAX_EVIDENCE_DOCUMENTS
from backend.modules.public_apps.external_apps import (
    create_external_app,
    project_external_app,
    project_external_apps,
    revoke_external_app,
    validate_allowed_origins,
    validate_name,
)
from backend.modules.public_apps.sources import MAX_SOURCE_PROJECTS, external_owner

router = APIRouter(prefix="/projects", tags=["external-apps"], route_class=SecretSafeRoute)

EXTERNAL_APP_TARGET = "external_app"


class ExternalAppCreate(BaseModel):
    model_config = {"extra": "forbid"}

    name: str
    allowed_origins: list[str] = []
    access: PublicAppAccessUpdate
    #: Other projects the app reads. Each must be a project the registrant reads and
    #: stays pending until its owners approve it.
    source_project_ids: list[uuid.UUID] = Field(
        default_factory=list, max_length=MAX_SOURCE_PROJECTS
    )
    #: Documents the app releases to its users as evidence. Each must be a document
    #: the registrant reads in the app's project or one of its approved sources.
    evidence_document_ids: list[uuid.UUID] = Field(
        default_factory=list, max_length=MAX_EVIDENCE_DOCUMENTS
    )


class ExternalAppUpdate(BaseModel):
    model_config = {"extra": "forbid"}

    name: Optional[str] = None
    allowed_origins: Optional[list[str]] = None
    #: The complete list of source projects; omitted, they are left as they are.
    source_project_ids: Optional[list[uuid.UUID]] = Field(
        default=None, max_length=MAX_SOURCE_PROJECTS
    )
    #: The complete list of evidence documents; omitted, they are left as they are.
    evidence_document_ids: Optional[list[uuid.UUID]] = Field(
        default=None, max_length=MAX_EVIDENCE_DOCUMENTS
    )


class ExternalAppRead(BaseModel):
    id: uuid.UUID
    name: str
    #: The public app id the SDK sends. Not a secret.
    app_id: str
    #: Exact web origins; the plain-http ones are localhost, for development only.
    allowed_origins: list[str]
    created_at: datetime
    access: PublicAppAccessRead
    #: The source projects and where each approval stands.
    sources: list[PublicAppSourceRead] = Field(default_factory=list)
    #: The documents the app releases to its users as evidence.
    evidence_documents: list[PublicAppEvidenceDocumentRead] = Field(default_factory=list)


class ExternalAppList(BaseModel):
    writeback_warnings: list[str] = Field(default_factory=list)
    writeback_review: Optional[WritebackReview] = None
    apps: list[ExternalAppRead]
    #: Whether the caller may register, change and revoke apps here.
    can_manage: bool


def _owner(row: ExternalApp) -> AccessOwner:
    return AccessOwner(tenant_id=row.tenant_id, project_id=row.project_id, external_app_id=row.id)


def _read(session: Any, row: ExternalApp, user: AuthUser) -> ExternalAppRead:
    return ExternalAppRead(
        id=row.id,
        name=row.name,
        app_id=row.app_id,
        allowed_origins=list(row.allowed_origins),
        created_at=row.created_at,
        access=access_read(access_policy(session, _owner(row)), _owner(row)),
        sources=source_reads(session, external_owner(row), user),
        evidence_documents=evidence_reads(session, external_owner(row), user),
    )


def _project_or_404(session: Any, project_id: uuid.UUID) -> Project:
    project = session.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    return project


def _can_manage(session: Any, project: Project, user: AuthUser, request: Request) -> bool:
    return (
        has_capability(session, project.id, user, "app.write")
        and has_capability(session, project.id, user, "ontology.data.read")
        and _has_publishing_tenant_capability(request, user, project.tenant_id)
    )


def _require_project_manage(
    session: Any, project_id: uuid.UUID, user: AuthUser, request: Request, *, releasing: bool = True
) -> uuid.UUID:
    """The publishing capabilities, at the project; returns the actor.

    ``releasing`` also requires a project that may be released publicly; a
    revoke or a test releases nothing and does not.
    """

    verify_project_capability(session, project_id, user, "app.write")
    verify_project_capability(session, project_id, user, "ontology.data.read")
    project = _project_or_404(session, project_id)
    if not _has_publishing_tenant_capability(request, user, project.tenant_id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Registering an app requires the {PUBLISH_TENANT_CAPABILITY} capability",
        )
    verify_project_export_controls(
        session, project_id, user, operation=ProjectPolicyOperation.ASSET_READ_CONTENT
    )
    if current_project_branch_id() is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="External apps read Main. Manage them from Main.",
        )
    if not releasing:
        return parse_actor(user)
    try:
        assert_project_publicly_releasable(session, project_id)
    except PublicReleaseForbiddenError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="This project's data may not be released publicly.",
        ) from exc
    return parse_actor(user)


def _app_or_404(session: Any, project_id: uuid.UUID, app_id: uuid.UUID, **kw: Any) -> ExternalApp:
    row = project_external_app(session, project_id, app_id, **kw)
    if row is None:
        raise HTTPException(status_code=404, detail="App not found")
    return row


def _audit(
    session: Any, request: Request, user: AuthUser, event_type: str, row: ExternalApp
) -> None:
    record_event(
        session=session,
        event_type=event_type,
        actor=user,
        target_type=EXTERNAL_APP_TARGET,
        target_id=str(row.id),
        ip_address=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
        details={
            **({"api_key_id": str(user.api_key_id)} if user.api_key_id else {}),
            "project_id": str(row.project_id),
            "app_id": row.app_id,
            "name": row.name,
            "allowed_origins": list(row.allowed_origins),
        },
        required=True,
    )


def _checked(value: Any, check: Any) -> Any:
    try:
        return check(value)
    except InvalidPublicAppAccess as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/{project_id}/external-apps", response_model=ExternalAppList)
def list_external_apps(
    project_id: uuid.UUID,
    request: Request,
    user: AuthUser = Depends(get_current_user),
) -> ExternalAppList:
    """The project's registered apps, for the people who may manage them."""

    with get_session() as session:
        verify_project_capability(session, project_id, user, "app.read")
        project = _project_or_404(session, project_id)
        if not _can_manage(session, project, user, request):
            return ExternalAppList(apps=[], can_manage=False)
        rows = project_external_apps(session, project_id)
        review = app_review(session, project_id, user)
        return ExternalAppList(
            apps=[_read(session, row, user) for row in rows],
            can_manage=True,
            writeback_warnings=warnings_of(review),
            writeback_review=review,
        )


@router.post("/{project_id}/external-apps", response_model=ExternalAppRead, status_code=201)
def register_external_app(
    project_id: uuid.UUID,
    body: ExternalAppCreate,
    request: Request,
    user: AuthUser = Depends(get_current_user),
) -> ExternalAppRead:
    """Register an app with its allowed origins and access settings."""

    with get_session() as session:
        actor_id = _require_project_manage(session, project_id, user, request)
        project = _project_or_404(session, project_id)
        row = create_external_app(
            session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            name=_checked(body.name, validate_name),
            allowed_origins=_checked(body.allowed_origins, validate_allowed_origins),
            actor_id=actor_id,
        )
        apply_sources(
            session,
            request,
            user=user,
            actor_id=actor_id,
            owner=external_owner(row),
            target_id=str(row.id),
            requested=body.source_project_ids,
        )
        apply_evidence_documents(
            session,
            request,
            user=user,
            actor_id=actor_id,
            owner=external_owner(row),
            target_id=str(row.id),
            requested=body.evidence_document_ids,
        )
        deferred_audit_ids: list[str] = []
        apply_access_update(
            session,
            request,
            user=user,
            actor_id=actor_id,
            owner=_owner(row),
            body=body.access,
            target_type=EXTERNAL_APP_TARGET,
            target_id=str(row.id),
            audit_details={"app_id": row.app_id},
            deferred_audit_ids=deferred_audit_ids,
        )
        _audit(session, request, user, "external_app.registered", row)
        session.commit()
        from backend.core.ops.audit_streaming import enqueue_delivery

        for audit_id in deferred_audit_ids:
            enqueue_delivery(audit_id, session)
        session.refresh(row)
        return _read(session, row, user)


@router.patch("/{project_id}/external-apps/{external_app_id}", response_model=ExternalAppRead)
def update_external_app(
    project_id: uuid.UUID,
    external_app_id: uuid.UUID,
    body: ExternalAppUpdate,
    request: Request,
    user: AuthUser = Depends(get_current_user),
) -> ExternalAppRead:
    """Rename the app, change the origins allowed to call Lodge as it, or change
    its source projects or evidence documents."""

    with get_session() as session:
        actor_id = _require_project_manage(session, project_id, user, request)
        row = _app_or_404(session, project_id, external_app_id, for_update=True)
        if body.name is not None:
            row.name = _checked(body.name, validate_name)
        if body.allowed_origins is not None:
            row.allowed_origins = _checked(body.allowed_origins, validate_allowed_origins)
        if body.source_project_ids is not None:
            apply_sources(
                session,
                request,
                user=user,
                actor_id=actor_id,
                owner=external_owner(row),
                target_id=str(row.id),
                requested=body.source_project_ids,
            )
        if body.evidence_document_ids is not None:
            apply_evidence_documents(
                session,
                request,
                user=user,
                actor_id=actor_id,
                owner=external_owner(row),
                target_id=str(row.id),
                requested=body.evidence_document_ids,
            )
        session.add(row)
        _audit(session, request, user, "external_app.updated", row)
        session.commit()
        session.refresh(row)
        return _read(session, row, user)


@router.put(
    "/{project_id}/external-apps/{external_app_id}/access", response_model=PublicAppAccessRead
)
def update_external_app_access(
    project_id: uuid.UUID,
    external_app_id: uuid.UUID,
    body: PublicAppAccessUpdate,
    request: Request,
    user: AuthUser = Depends(get_current_user),
) -> PublicAppAccessRead:
    """Set how the app's users sign in. Takes effect on the next request."""

    with get_session() as session:
        actor_id = _require_project_manage(session, project_id, user, request)
        row = _app_or_404(session, project_id, external_app_id)
        policy = apply_access_update(
            session,
            request,
            user=user,
            actor_id=actor_id,
            owner=_owner(row),
            body=body,
            target_type=EXTERNAL_APP_TARGET,
            target_id=str(row.id),
            audit_details={"app_id": row.app_id},
        )
        session.commit()
        session.refresh(policy)
        return access_read(policy, _owner(row))


@router.post("/{project_id}/external-apps/access/test", response_model=PublicAppAccessTestResult)
def test_external_app_access(
    project_id: uuid.UUID,
    body: PublicAppAccessTest,
    request: Request,
    external_app_id: Optional[uuid.UUID] = None,
    user: AuthUser = Depends(get_current_user),
) -> PublicAppAccessTestResult:
    """Derive and fetch what the settings name, without saving them.

    ``external_app_id`` names a registered app whose stored shared secret may
    stand in for one that is not re-entered.
    """

    with get_session() as session:
        _require_project_manage(session, project_id, user, request, releasing=False)
        stored_secret_set = False
        if external_app_id is not None:
            row = _app_or_404(session, project_id, external_app_id)
            policy = access_policy(session, _owner(row))
            stored_secret_set = policy is not None and policy.shared_secret_encrypted is not None
    return run_access_test(body, stored_secret_set=stored_secret_set)


@router.delete(
    "/{project_id}/external-apps/{external_app_id}",
    status_code=204,
    response_class=Response,
)
def revoke_external_app_route(
    project_id: uuid.UUID,
    external_app_id: uuid.UUID,
    request: Request,
    user: AuthUser = Depends(get_current_user),
) -> Response:
    """Stop serving the app. Every public route of its id becomes a 404."""

    with get_session() as session:
        actor_id = _require_project_manage(session, project_id, user, request, releasing=False)
        row = _app_or_404(session, project_id, external_app_id, for_update=True)
        revoke_external_app(session, row, actor_id=actor_id)
        _audit(session, request, user, "external_app.revoked", row)
        session.commit()
    return Response(status_code=204)


__all__ = ["router"]
