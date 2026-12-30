"""Provider scopes and the identity carried by a signed OAuth handshake."""

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace

from fastapi import HTTPException, status
from sqlmodel import Session

from backend.api.deps import get_session
from backend.core.auth.base import AuthUser
from backend.core.connectors.oauth import OAuthProviderSpec, get_provider
from backend.core.connectors.oauth.catalog_apps import SLACK_SEND_SCOPES
from backend.core.connectors.oauth.google import DIRECTORY_ALIAS_SCOPE, DIRECTORY_USER_SCOPE
from backend.core.connectors.sources import SourceRegistry
from backend.core.connectors.sources.registry import SourceRegistryError
from backend.core.connectors.sources.spec import ConfigSpec
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.users import User
from backend.models.projects.projects import Project


def _resolve_oauth_connector(connector_type: str) -> tuple[ConfigSpec, OAuthProviderSpec]:
    """Resolve connector type -> registered source spec -> OAuth provider spec."""
    try:
        source_cls = SourceRegistry.get(connector_type)
    except SourceRegistryError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Unknown connector_type: {connector_type}",
        ) from exc

    source_spec = source_cls.spec()
    if not source_spec.supports_oauth:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Connector type {connector_type!r} does not support OAuth; "
                "create it with POST /api/connectors instead."
            ),
        )

    provider_key = source_spec.oauth_provider_key or source_spec.connector_type
    try:
        provider_spec = get_provider(provider_key)
    except KeyError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                f"Connector type {connector_type!r} declares OAuth provider "
                f"{provider_key!r}, but no provider is registered for it."
            ),
        ) from exc
    return source_spec, provider_spec


def provider_for_access(provider: OAuthProviderSpec, actions: list[str]) -> OAuthProviderSpec:
    """Request provider write scopes only for reviewed connector write actions."""
    scopes = provider.scopes
    if provider.key == "gmail" and "gmail.send" not in actions:
        scopes = tuple(scope for scope in scopes if not scope.endswith("/gmail.send"))
    if provider.key == "google_drive" and not any(
        action.startswith("google_drive.") for action in actions
    ):
        scopes = tuple(
            scope for scope in scopes if scope != "https://www.googleapis.com/auth/spreadsheets"
        )
    # Each directory change has its own Google scope: asked for only when that
    # change is allowed, so adding aliases never asks to edit staff accounts.
    if provider.key == "google_directory":
        scopes = tuple(
            scope
            for scope in scopes
            if (scope != DIRECTORY_ALIAS_SCOPE or "google_directory.Alias.create" in actions)
            and (scope != DIRECTORY_USER_SCOPE or "google_directory.User.update" in actions)
        )
    # Write scopes for providers whose consent screen lists them: asked for
    # only when a change through that provider is allowed.
    write_scopes = {
        "airtable": ("data.records:write",),
        "onedrive": ("Files.ReadWrite",),
        "jira": ("write:jira-work",),
        "slack": SLACK_SEND_SCOPES,
        "asana": ("tasks:write", "stories:write"),
    }
    if provider.key in write_scopes and not any(
        action.startswith(f"{provider.key}.") for action in actions
    ):
        scopes = tuple(scope for scope in scopes if scope not in write_scopes[provider.key])
    return replace(provider, scopes=scopes)


@contextmanager
def callback_identity(project_id: uuid.UUID, user_id: uuid.UUID) -> Iterator[uuid.UUID | None]:
    """Restore the handshake's live user, never an anonymous or system writer.

    Only call after checking signed-session state, expiry and connector type.
    The callback retains its project-capability, policy and account-version
    checks before storing credentials. No browser credential is required on
    the provider redirect, so its database identity comes from that handshake.
    """
    with (
        tenant_scope(None),
        principal_scope(AccessPrincipal("user", str(user_id))),
        get_session() as session,
    ):
        person = signin_owner(session, user_id)
        project = session.get(Project, project_id)
        if project is None:
            raise HTTPException(400, "Project no longer exists; please restart the connect flow.")
        tenant_id = project.tenant_id
        principal = AccessPrincipal("user", person.user_id, system_admin=person.is_admin)
    with tenant_scope(tenant_id), principal_scope(principal):
        yield tenant_id


def signin_owner(session: Session, user_id: uuid.UUID) -> AuthUser:
    """The person who started a sign-in, as their account stands now.

    The provider redirect carries no Lodge credential, so the callback reads the
    account again. A bare id would lose a platform admin's authority and refuse
    the project they started from.
    """
    owner = session.get(User, user_id)
    if owner is None or not owner.is_active:
        raise HTTPException(403, "The connection owner is unavailable. Restart sign-in.")
    return AuthUser(
        user_id=str(owner.id),
        email=owner.email,
        display_name=owner.display_name,
        is_admin=owner.is_admin,
        tenant_id=owner.tenant_id,
    )
