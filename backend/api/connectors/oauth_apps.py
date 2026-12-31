"""Self-serve OAuth app setup for connectors.

System administrators save a shared registration for every tenant. Tenant
administrators can save an organisation-owned override. Neither operation
connects a customer account; each customer separately authorizes their account.

- ``GET /api/connectors/oauth/apps`` describes every provider app for the
  caller's tenant, or for a project's tenant with ``project_id``: its status,
  the exact redirect URIs and scopes to register, and the provider's setup
  steps. Secret values are never returned.
- ``PUT /api/connectors/oauth/{connector_type}/tenant-client`` stores the
  provider's client ID and secret for that tenant in one transaction.
"""

from __future__ import annotations

import uuid
from functools import cache
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field, field_validator
from sqlmodel import Session

from backend.api.auth import get_current_user, require_system_admin
from backend.api.auth.tenant_capabilities import has_tenant_capability
from backend.api.connectors.oauth import _connector_redirect_uri, _resolve_oauth_connector
from backend.api.deps import (
    get_session,
    parse_actor,
    verify_project_access,
    verify_project_capability,
)
from backend.core.auth.base import AuthUser
from backend.core.auth.system_admin import is_system_admin_request
from backend.core.connectors.oauth import OAuthProviderSpec, get_provider
from backend.core.connectors.oauth.providers import (
    OAuthClientStatus,
    client_credentials_status,
)
from backend.core.connectors.sources import SourceRegistry
from backend.core.middleware.tenant_context import get_tenant_id
from backend.modules.events.bus import emit_domain_event
from backend.modules.tenants.secrets import (
    InvalidSecretValueError,
    TenantNotWritableError,
    TenantSecretError,
    set_secret,
)

router = APIRouter(prefix="/connectors/oauth", tags=["connectors"])

#: The tenant capability that administers connector sign-in for a tenant. It is
#: the same capability that gates the connector type catalog and admin routes.
TENANT_OAUTH_CLIENT_CAPABILITY = "tenant.integration.manage"


class OAuthAppConnector(BaseModel):
    connector_type: str
    display_name: str
    redirect_uri: str
    scopes: list[str]
    required_apis: list[str]


class OAuthAppSetup(BaseModel):
    secret_namespace: str
    app_name: str
    console_url: str
    steps: list[str]
    status: OAuthClientStatus
    connectors: list[OAuthAppConnector]
    configuration_scope: Literal["platform", "tenant"] = "tenant"


class OAuthAppsRead(BaseModel):
    can_configure: bool
    apps: list[OAuthAppSetup]


class OAuthClientWrite(BaseModel):
    project_id: uuid.UUID | None = None
    client_id: str = Field(min_length=1, max_length=8192)
    client_secret: str = Field(min_length=1, max_length=8192)
    app_slug: str | None = Field(default=None, pattern=r"^[A-Za-z0-9][A-Za-z0-9-]*$")
    # Slack signs button clicks and forms with this, separately from sign-in.
    signing_secret: str | None = Field(default=None, min_length=1, max_length=8192)
    environment: Literal["production", "sandbox"] | None = None

    @field_validator("client_id", "client_secret")
    @classmethod
    def _strip(cls, value: str) -> str:
        # Values pasted from a provider console often carry a trailing newline.
        value = value.strip()
        if not value:
            raise ValueError("must not be blank")
        return value


def _require_different_keys(body: OAuthClientWrite) -> None:
    """Refuse one value pasted into two boxes: sign-in would only fail later."""
    named = [("client ID", body.client_id), ("client secret", body.client_secret)]
    if body.signing_secret:
        named.append(("signing secret", body.signing_secret.strip()))
    for index, (name, value) in enumerate(named):
        for earlier, other in named[:index]:
            if value == other:
                raise HTTPException(
                    422,
                    f"The {earlier} and {name} are the same. Copy each one from its own "
                    "field in the app's settings.",
                )


def _oauth_app_tenant(
    session: Session, user: AuthUser, project_id: uuid.UUID | None
) -> uuid.UUID | None:
    """The tenant whose OAuth apps the caller is asking about.

    With a project, it is the project's tenant, reached through the same
    project gate as the authorize route. Without one, it is the caller's
    ambient tenant, as for every tenant admin surface.
    """
    if project_id is None:
        return get_tenant_id() or user.tenant_id
    project = verify_project_access(session, project_id, user)
    verify_project_capability(
        session, project_id, user, "connector.read", detail="Project not found"
    )
    return project.tenant_id


def can_configure_tenant_oauth_client(user: AuthUser, tenant_id: uuid.UUID | None) -> bool:
    """Whether the caller administers connector sign-in for ``tenant_id``.

    Callers must already have confined ``tenant_id`` to the caller (project
    gate or ambient tenant). A tenantless project has nowhere to store a
    tenant client.
    """
    return tenant_id is not None and has_tenant_capability(
        user, TENANT_OAUTH_CLIENT_CAPABILITY, tenant_id=tenant_id
    )


@cache
def _oauth_connectors() -> dict[str, tuple[tuple[str, str, OAuthProviderSpec], ...]]:
    """OAuth connector types grouped by the tenant app registration they share.

    Source and provider registration happen at import, so this is built once.
    """
    grouped: dict[str, list[tuple[str, str, OAuthProviderSpec]]] = {}
    for connector_type in SourceRegistry.list_types():
        try:
            spec = SourceRegistry.get(connector_type).spec()
        except NotImplementedError:
            continue
        if not spec.supports_oauth:
            continue
        provider = get_provider(spec.oauth_provider_key or connector_type)
        if provider.app is not None:
            grouped.setdefault(provider.app.namespace, []).append(
                (connector_type, spec.display_name, provider)
            )
    return {namespace: tuple(rows) for namespace, rows in sorted(grouped.items())}


def _app_setup(
    request: Request,
    connectors: tuple[tuple[str, str, OAuthProviderSpec], ...],
    app_status: OAuthClientStatus,
) -> OAuthAppSetup:
    app = connectors[0][2].app
    assert app is not None
    return OAuthAppSetup(
        secret_namespace=app.namespace,
        app_name=app.app_name,
        console_url=app.console_url,
        steps=list(app.steps),
        status=app_status,
        connectors=[
            OAuthAppConnector(
                connector_type=connector_type,
                display_name=display_name,
                redirect_uri=_connector_redirect_uri(
                    request=request, connector_type=connector_type
                ),
                scopes=list(provider.scopes),
                required_apis=list(provider.required_apis),
            )
            for connector_type, display_name, provider in connectors
        ],
    )


@router.get("/apps", response_model=OAuthAppsRead)
def list_oauth_apps(
    request: Request,
    project_id: uuid.UUID | None = Query(None),
    user: AuthUser = Depends(get_current_user),
) -> OAuthAppsRead:
    """Describe each provider's OAuth app for the tenant. Never returns secrets.

    Any project member may read a project's view, so the connect dialog can
    tell them to ask an administrator. Without a project, only a tenant
    administrator may read it.
    """
    platform_admin = is_system_admin_request(user)
    with get_session() as session:
        tenant_id = _oauth_app_tenant(session, user, project_id)
        if tenant_id is None and project_id is None and not platform_admin:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Select a tenant to see its connector sign-in apps.",
            )
        can_configure = platform_admin or can_configure_tenant_oauth_client(user, tenant_id)
        if project_id is None and not can_configure:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"This action requires the {TENANT_OAUTH_CLIENT_CAPABILITY} capability",
            )
    return OAuthAppsRead(
        can_configure=can_configure,
        apps=[
            _app_setup(
                request, connectors, client_credentials_status(connectors[0][2], tenant_id)
            ).model_copy(update={"configuration_scope": "platform" if platform_admin else "tenant"})
            for connectors in _oauth_connectors().values()
        ],
    )


@router.put("/{connector_type}/tenant-client", response_model=OAuthAppSetup)
def save_tenant_oauth_client(
    connector_type: str,
    body: OAuthClientWrite,
    request: Request,
    user: AuthUser = Depends(get_current_user),
) -> OAuthAppSetup:
    """Store the tenant's own OAuth client for this connector's provider.

    Writes ``<namespace>.client_id`` and ``<namespace>.client_secret`` in one
    transaction, so a failure leaves neither half behind. The response carries
    the updated status only; the values are never echoed.
    """
    _, provider = _resolve_oauth_connector(connector_type)
    namespace = provider.tenant_secret_namespace
    if not namespace:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"{provider.display_name} does not support a tenant OAuth app.",
        )
    with get_session() as session:
        tenant_id = _oauth_app_tenant(session, user, body.project_id)
        if tenant_id is None or not can_configure_tenant_oauth_client(user, tenant_id):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=(
                    f"Only an administrator of this tenant can set up "
                    f"{provider.display_name} sign-in."
                ),
            )
        _require_different_keys(body)
        if connector_type == "github" and not body.app_slug:
            raise HTTPException(422, "Enter the GitHub App name from its installation URL.")
        if connector_type != "quickbooks" and body.environment is not None:
            raise HTTPException(
                422, "Environment selection is only supported for QuickBooks Online."
            )
        actor_id = parse_actor(user)
        try:
            for suffix, value in (
                ("client_id", body.client_id),
                ("client_secret", body.client_secret),
            ):
                set_secret(
                    session,
                    tenant_id=tenant_id,
                    key=f"{namespace}.{suffix}",
                    value=value,
                    actor_id=actor_id,
                )
            if connector_type == "github" and body.app_slug is not None:
                set_secret(
                    session,
                    tenant_id=tenant_id,
                    key="oauth.github.app_slug",
                    value=body.app_slug,
                    actor_id=actor_id,
                )
            if connector_type == "slack" and body.signing_secret:
                set_secret(
                    session,
                    tenant_id=tenant_id,
                    key="oauth.slack.signing_secret",
                    value=body.signing_secret.strip(),
                    actor_id=actor_id,
                )
            if connector_type == "quickbooks":
                from backend.core.connectors.oauth.quickbooks_callback import (
                    QUICKBOOKS_ENVIRONMENT_SECRET_KEY,
                )

                set_secret(
                    session,
                    tenant_id=tenant_id,
                    key=QUICKBOOKS_ENVIRONMENT_SECRET_KEY,
                    value=body.environment or "production",
                    actor_id=actor_id,
                )
        except TenantSecretError as exc:
            # Never leave one half behind: a half-configured tenant client
            # blocks sign-in until someone notices and repairs it.
            session.rollback()
            if isinstance(exc, TenantNotWritableError):
                raise HTTPException(status_code=404, detail="Tenant not found") from exc
            if isinstance(exc, InvalidSecretValueError):
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
                ) from exc
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Secret store error. Check server logs.",
            ) from exc
        emit_domain_event(
            session,
            "tenant.oauth_client.updated",
            actor_id=actor_id,
            tenant_id=tenant_id,
            payload={"secret_namespace": namespace, "connector_type": connector_type},
        )
        session.commit()
    return _app_setup(request, _oauth_connectors()[namespace], "ready_tenant_client")


@router.put("/{connector_type}/platform-client", response_model=OAuthAppSetup)
def save_platform_oauth_client(
    connector_type: str,
    body: OAuthClientWrite,
    request: Request,
    user: AuthUser = Depends(require_system_admin),
) -> OAuthAppSetup:
    """Save one encrypted registration shared by all tenants without an override."""
    from sqlalchemy.dialects.postgresql import insert

    from backend.core.connectors.security.crypto import encrypt_credentials
    from backend.models.base import utcnow
    from backend.models.connectors.oauth_apps import PlatformOAuthApp

    _, provider = _resolve_oauth_connector(connector_type)
    namespace = provider.tenant_secret_namespace
    if not namespace or provider.app is None:
        raise HTTPException(400, "This connector does not support shared OAuth app setup.")
    if body.project_id is not None:
        raise HTTPException(422, "Platform setup must not specify a project.")
    _require_different_keys(body)
    if connector_type == "github" and not body.app_slug:
        raise HTTPException(422, "Enter the GitHub App name from its installation URL.")
    if connector_type != "quickbooks" and body.environment is not None:
        raise HTTPException(422, "Environment selection is only supported for QuickBooks Online.")
    credentials = {"client_id": body.client_id, "client_secret": body.client_secret}
    if body.app_slug:
        credentials["app_slug"] = body.app_slug
    if connector_type == "slack" and body.signing_secret:
        credentials["signing_secret"] = body.signing_secret.strip()
    if connector_type == "quickbooks" and body.environment is not None:
        credentials["environment"] = body.environment
    ciphertext = encrypt_credentials(credentials)
    with get_session() as session:
        statement = insert(PlatformOAuthApp).values(
            namespace=namespace, credentials_encrypted=ciphertext
        )
        session.execute(
            statement.on_conflict_do_update(
                index_elements=["namespace"],
                set_={"credentials_encrypted": ciphertext, "updated_at": utcnow()},
            )
        )
        emit_domain_event(
            session,
            "platform.oauth_client.updated",
            actor_id=parse_actor(user),
            tenant_id=None,
            payload={"secret_namespace": namespace, "connector_type": connector_type},
        )
        session.commit()
    return _app_setup(
        request, _oauth_connectors()[namespace], "ready_deployment_client"
    ).model_copy(update={"configuration_scope": "platform"})
