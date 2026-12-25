"""Persist reviewed connection access before leaving for provider sign-in."""

import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from backend.api.auth import get_current_user
from backend.api.connectors.oauth import _resolve_oauth_connector, start_oauth
from backend.api.connectors.oauth_session import S_SETUP_ONLY
from backend.api.deps import get_session, verify_project_access
from backend.core.auth.base import AuthUser
from backend.core.connectors.oauth.providers import client_credentials_status
from backend.core.connectors.security.grants import ConnectionAccess, create_account

router = APIRouter(prefix="/connectors/oauth", tags=["connectors"])


class OAuthStart(BaseModel):
    project_id: uuid.UUID
    config: dict = Field(default_factory=dict)
    access: ConnectionAccess = Field(default_factory=ConnectionAccess)
    next: str
    pipeline_definition_id: uuid.UUID | None = None
    pipeline_node_key: str | None = None
    #: The provider account to suggest on the sign-in page, such as the one a
    #: connection read as before its login was switched.
    login_hint: str | None = Field(default=None, max_length=320)


@router.post("/{connector_type}/start")
def begin_connection(
    connector_type: str,
    body: OAuthStart,
    request: Request,
    user: AuthUser = Depends(get_current_user),
) -> dict:
    spec, provider = _resolve_oauth_connector(connector_type)
    if user.granted_scopes is not None:
        raise HTTPException(
            status_code=403, detail="Sign in to Lodge to connect a provider account."
        )
    with get_session() as session:
        project = verify_project_access(
            session, body.project_id, user, capability="asset.write.content"
        )
        if client_credentials_status(provider, project.tenant_id) not in {
            "ready_tenant_client",
            "ready_deployment_client",
        }:
            raise HTTPException(
                status_code=503,
                detail="Provider sign-in is not available. Lodge administration must finish setup.",
            )
        account = create_account(
            session,
            project=project,
            user=user,
            connector_type=connector_type,
            display_name=spec.display_name,
            credentials={},
            config=body.config,
            access=body.access,
        )
        account.status = "pending"
        session.add(account)
        session.commit()
        account_id = account.id
    response = start_oauth(
        connector_type=connector_type,
        request=request,
        project_id=body.project_id,
        user=user,
        next_path=body.next,
        pipeline_definition_id=body.pipeline_definition_id,
        pipeline_node_key=body.pipeline_node_key,
        account_id=account_id,
        login_hint=body.login_hint,
    )
    if response.status_code >= 400:
        raise HTTPException(
            status_code=503,
            detail="Provider sign-in could not start. Try again or contact Lodge administration.",
        )
    request.session[S_SETUP_ONLY] = True
    from urllib.parse import urlsplit

    from backend.api.connectors.oauth import _connector_redirect_uri

    callback = urlsplit(_connector_redirect_uri(request=request, connector_type=connector_type))
    return {
        "authorize_url": response.headers["location"],
        "account_id": str(account_id),
        "callback_origin": f"{callback.scheme}://{callback.netloc}",
    }
