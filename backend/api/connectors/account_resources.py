"""Owner-only resource discovery; shared consumers cannot enumerate the account."""

import uuid
from typing import Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlmodel import select

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    verify_project_access,
    verify_project_export_controls,
)
from backend.core.auth.base import AuthUser
from backend.core.connectors.oauth.account_tokens import account_credentials
from backend.core.connectors.oauth.flow import OAuthFlowError
from backend.core.connectors.oauth.resources import list_resources
from backend.core.connectors.security.policy import enforce_tenant_connector_policy
from backend.models.connectors.accounts import ConnectorAccount

router = APIRouter(prefix="/connectors/accounts", tags=["connectors"])


@router.get("/{account_id}/resources")
def account_resources(
    account_id: uuid.UUID,
    project_id: uuid.UUID,
    kind: Literal["groups", "resources"] = "resources",
    parent: str = "root",
    group: str = "",
    cursor: str | None = None,
    search: str = Query(default="", max_length=200),
    user: AuthUser = Depends(get_current_user),
) -> dict:
    if user.granted_scopes is not None or user.principal_kind != "user":
        raise HTTPException(403, "Sign in to choose account resources")
    with get_session() as session:
        project = verify_project_access(session, project_id, user, capability="asset.write.content")
        verify_project_export_controls(
            session, project_id, user, operation=ProjectPolicyOperation.ASSET_READ_METADATA
        )
        account = session.exec(
            select(ConnectorAccount).where(ConnectorAccount.id == account_id).with_for_update()
        ).one_or_none()
        if (
            account is None
            or account.tenant_id != project.tenant_id
            or str(account.owner_user_id) != user.user_id
            or account.status not in {"configuring", "active"}
        ):
            raise HTTPException(404, "Connection not found")
        enforce_tenant_connector_policy(
            session,
            project.tenant_id,
            audience=account.audience,
            actions=["read"],
            background=False,
        )
        try:
            credentials = account_credentials(session, account)
            # Persist rotation even if the following resource request fails.
            session.commit()
            result = list_resources(
                account.connector_type,
                credentials,
                kind=kind,
                parent=parent,
                group=group,
                cursor=cursor,
                search=search,
            )
            if account.connector_type == "github" and kind == "groups":
                from backend.core.connectors.oauth.github_installation import (
                    github_installation_url,
                )

                result["installation_url"] = github_installation_url(
                    uuid.UUID(credentials["oauth_client_tenant_id"])
                    if credentials.get("oauth_client_tenant_id")
                    else None
                )
            return result
        except (OAuthFlowError, httpx.HTTPError, KeyError, TypeError, ValueError) as exc:
            raise HTTPException(
                502, "Could not load account resources. Try again or reconnect your account."
            ) from exc
