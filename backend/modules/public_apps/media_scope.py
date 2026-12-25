"""Recheck an app viewer before redeeming a server-signed media capability.

The media issuer must authenticate the complete token before passing its binding
here. This module never authenticates an unsigned payload or grants asset access:
callers still read the exact token-bound asset through the ordinary governed reader.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, replace
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Literal, cast
from uuid import UUID

from pydantic import BaseModel, ConfigDict, ValidationError, field_validator
from sqlmodel import col, select

from backend.core.auth.base import AuthUser
from backend.core.db.session import get_session
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.guests import Guest, GuestIdentity, GuestSession
from backend.modules.guests.identity import refuse_or_viewer
from backend.modules.guests.viewer import AppViewer, ViewerRefused
from backend.modules.public_apps.access import (
    ACCESS_LINK,
    ACCESS_MODES,
    canonical_json,
)
from backend.modules.public_apps.availability import workspace_is_visible
from backend.modules.public_apps.service import PublicAppScope, PublicAppUnavailable
from backend.modules.public_apps.viewer_sessions import active_member, live_session, member_viewer

if TYPE_CHECKING:
    from backend.api.public_apps.scope import PublicAppRequest

_current_app: ContextVar[PublicAppRequest | None] = ContextVar(
    "public_app_media_request", default=None
)


_read_project: ContextVar[UUID | None] = ContextVar("public_app_read_project", default=None)


@contextmanager
def reading_project(project_id: UUID) -> Iterator[None]:
    """The project the admitted read resolved to: the app's own or an approved source."""
    token = _read_project.set(project_id)
    try:
        yield
    finally:
        _read_project.reset(token)


class PublicAppMediaUnavailable(LookupError):
    """The issuing app or viewer no longer admits this media capability."""


class _Binding(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    version: Literal[1]
    app_token: str
    publication_id: UUID
    tenant_id: UUID | None
    project_id: UUID
    #: The project the minting read resolved to when it was not the app's own: a
    #: source project, readable only while it is still approved.
    read_project_id: UUID | None = None
    mode: str
    policy: str | None
    principal_kind: Literal["public_app", "guest", "user"]
    principal_id: str
    subject: str | None
    issuer: str | None
    session_id: UUID | None
    credential_expires_at: datetime | None

    @field_validator("mode")
    @classmethod
    def _known_mode(cls, value: str) -> str:
        if value not in ACCESS_MODES:
            raise ValueError("unknown access mode")
        return value


def _policy(scope: PublicAppScope) -> str | None:
    if scope.sign_in is None:
        return None
    return hashlib.sha256(canonical_json(asdict(scope.sign_in)).encode()).hexdigest()


@contextmanager
def bind_public_app_request(app: PublicAppRequest) -> Iterator[None]:
    token = _current_app.set(app)
    try:
        yield
    finally:
        _current_app.reset(token)


def current_public_app_request() -> PublicAppRequest | None:
    """The admitted app request this read runs inside, if any."""
    return _current_app.get()


def capture_public_app_media_binding() -> dict[str, Any] | None:
    """Capture inside an admitted app read; include this in the media signature."""
    app = _current_app.get()
    if app is None:
        return None
    viewer = app.viewer
    binding = _Binding(
        version=1,
        app_token=app.token,
        publication_id=app.scope.publication_id,
        tenant_id=app.scope.tenant_id,
        project_id=app.scope.project_id,
        read_project_id=_read_project.get(),
        mode=app.scope.mode,
        policy=_policy(app.scope),
        principal_kind=cast(Literal["public_app", "guest", "user"], app.principal.principal_kind),
        principal_id=app.principal.user_id,
        subject=viewer.subject if viewer else None,
        issuer=viewer.issuer if viewer else None,
        session_id=viewer.session_id if viewer else None,
        credential_expires_at=viewer.credential_expires_at if viewer else None,
    )
    if viewer is not None and viewer.credential_expires_at is None:
        raise PublicAppMediaUnavailable("App credential has no expiry")
    return binding.model_dump(mode="json")


def _guest_viewer(binding: _Binding, scope: PublicAppScope) -> AppViewer:
    with get_session() as session, tenant_scope(scope.tenant_id):
        guest = session.get(Guest, UUID(binding.principal_id))
        if guest is None or guest.tenant_id != scope.tenant_id:
            raise PublicAppMediaUnavailable("Guest unavailable")
        if binding.mode == "guest_link":
            row = session.get(GuestSession, binding.session_id) if binding.session_id else None
            if (
                row is None
                or row.guest_id != guest.id
                or row.tenant_id != scope.tenant_id
                or row.app_workspace_id != scope.app_workspace_id
                or row.revoked_at is not None
                or row.expires_at <= datetime.now(timezone.utc)
            ):
                raise PublicAppMediaUnavailable("Session unavailable")
            method: Literal["sign_in_link", "identity_provider"] = "sign_in_link"
        else:
            identity = session.exec(
                select(GuestIdentity.id).where(
                    col(GuestIdentity.guest_id) == guest.id,
                    col(GuestIdentity.tenant_id) == scope.tenant_id,
                    col(GuestIdentity.issuer) == binding.issuer,
                    col(GuestIdentity.subject) == binding.subject,
                )
            ).first()
            if identity is None or scope.sign_in is None or binding.issuer != scope.sign_in.issuer:
                raise PublicAppMediaUnavailable("Identity unavailable")
            method = "identity_provider"
        viewer = refuse_or_viewer(
            session,
            guest,
            method=method,
            scope=str(scope.publication_id),
            subject=binding.subject or str(guest.id),
            claims={},
        )
        return replace(
            viewer,
            issuer=binding.issuer,
            session_id=binding.session_id,
            credential_expires_at=binding.credential_expires_at,
        )


def _viewer(binding: _Binding, scope: PublicAppScope) -> AppViewer | None:
    if binding.mode == ACCESS_LINK and binding.principal_kind == "public_app":
        return None
    expiry = binding.credential_expires_at
    if expiry is None or expiry.tzinfo is None or expiry <= datetime.now(timezone.utc):
        raise PublicAppMediaUnavailable("App credential expired")
    if binding.principal_kind == "guest":
        return _guest_viewer(binding, scope)
    if binding.principal_kind == "user" and binding.session_id is not None:
        return _member_viewer(binding, scope)
    raise PublicAppMediaUnavailable("Viewer binding changed")


def _member_viewer(binding: _Binding, scope: PublicAppScope) -> AppViewer:
    """A real user whose exchanged app session is still live and theirs."""
    if binding.session_id is None:
        raise PublicAppMediaUnavailable("Session unavailable")
    with get_session() as session, tenant_scope(scope.tenant_id):
        row = live_session(
            session, row_id=binding.session_id, scope=scope, user_id=binding.principal_id
        )
        user = active_member(session, user_id=row.user_id, scope=scope) if row else None
        if row is None or user is None:
            raise PublicAppMediaUnavailable("Member session unavailable")
        return member_viewer(user, row, scope)


@contextmanager
def public_app_media_read_scope(verified_binding: dict[str, Any]) -> Iterator[AuthUser]:
    """After token verification, recheck live access and enter this app's read scope."""
    from backend.api.public_apps.scope import PublicAppRequest, resolve_scope

    try:
        binding = _Binding.model_validate(verified_binding)
        scope = resolve_scope(binding.app_token)
        if (
            scope.publication_id != binding.publication_id
            or scope.project_id != binding.project_id
            or scope.tenant_id != binding.tenant_id
            or (
                binding.read_project_id is not None
                and binding.read_project_id != scope.project_id
                and binding.read_project_id not in scope.source_project_ids
            )
            or scope.mode != binding.mode
            or _policy(scope) != binding.policy
        ):
            raise PublicAppMediaUnavailable("App binding changed")
        viewer = _viewer(binding, scope)
        app = PublicAppRequest(scope, binding.app_token, viewer)
        if app.principal.user_id != binding.principal_id:
            raise PublicAppMediaUnavailable("Principal binding changed")
    except (ValidationError, ValueError, ViewerRefused, PublicAppUnavailable) as exc:
        raise PublicAppMediaUnavailable("App viewer unavailable") from exc
    with app.read_scope(), get_session() as session:
        if not workspace_is_visible(session, scope):
            raise PublicAppMediaUnavailable("App unavailable to viewer")
        yield app.principal
