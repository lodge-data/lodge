"""First-run instance setup routes for uninitialized Lodge deployments."""

from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException, Request, Response, status
from pydantic import BaseModel

from backend.api.auth.dependencies import AuthResponse, _check_login_rate, _set_auth_cookies
from backend.core.auth.base import AuthUser
from backend.core.auth.initial_setup import (
    DEFAULT_ORGANIZATION_NAME,
    DEFAULT_PROJECT_NAME,
    SetupAlreadyCompletedError,
    SetupCodeError,
    SetupValidationError,
    bootstrap_initial_admin,
    instance_needs_setup,
    require_setup_code,
)
from backend.core.auth.password_setup import PasswordPolicyError
from backend.core.auth.tokens import issue_token_pair

logger = logging.getLogger(__name__)
router = APIRouter()


class SetupStatusResponse(BaseModel):
    needs_setup: bool


class InitialSetupRequest(BaseModel):
    email: str
    display_name: str
    password: str
    organization_name: str = DEFAULT_ORGANIZATION_NAME
    project_name: str = DEFAULT_PROJECT_NAME
    setup_code: str = ""


@router.get("/setup/status", response_model=SetupStatusResponse)
def setup_status(response: Response) -> SetupStatusResponse:
    """Return whether this Lodge instance still needs first-run admin setup."""
    from backend.api.deps import get_session

    response.headers["Cache-Control"] = "no-store"
    with get_session() as session:
        return SetupStatusResponse(needs_setup=instance_needs_setup(session))


@router.post("/setup", response_model=AuthResponse, status_code=status.HTTP_201_CREATED)
def complete_initial_setup(
    body: InitialSetupRequest,
    request: Request,
    response: Response,
) -> AuthResponse:
    """Create the initial admin account and sign in on a fresh deployment.

    Requires the setup code from the server log. Permanently refuses once any
    user account exists in the database.
    """
    from backend.api.deps import get_session
    from backend.core.auth import sessions as auth_sessions
    from backend.core.ops.audit_log import record_event

    client_ip = request.client.host if request.client else "unknown"
    user_agent = request.headers.get("user-agent")
    _check_login_rate(client_ip)

    with get_session() as session:
        try:
            require_setup_code(session, body.setup_code)
            admin, tenant, project = bootstrap_initial_admin(
                session,
                email=body.email,
                password=body.password,
                display_name=body.display_name,
                organization_name=body.organization_name,
                project_name=body.project_name,
            )
        except (SetupAlreadyCompletedError, SetupCodeError) as exc:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=str(exc),
            ) from exc
        except (PasswordPolicyError, SetupValidationError) as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(exc),
            ) from exc

        token = issue_token_pair(admin)
        auth_user = AuthUser(
            user_id=str(admin.id),
            email=admin.email,
            display_name=admin.display_name,
            is_admin=admin.is_admin,
            tenant_id=admin.tenant_id,
            force_password_change=False,
        )
        session.commit()

        record_event(
            session=session,
            event_type="setup.completed",
            actor=auth_user,
            target_type="user",
            target_id=str(admin.id),
            ip_address=client_ip,
            user_agent=user_agent,
            details={"tenant_id": str(tenant.id), "project_id": str(project.id)},
        )
        auth_sessions.record_session(
            session,
            user_id=admin.id,
            refresh_token=token.refresh_token,
            user_agent=user_agent,
            ip_address=client_ip,
            auth_method="password",
        )

    _set_auth_cookies(response, token, request)
    logger.info("Initial instance setup completed for admin=%s", auth_user.email)
    return AuthResponse(
        user_id=auth_user.user_id,
        email=auth_user.email,
        display_name=auth_user.display_name,
        is_admin=auth_user.is_admin,
        tenant_id=auth_user.tenant_id,
        force_password_change=False,
    )


__all__ = [
    "InitialSetupRequest",
    "SetupStatusResponse",
    "complete_initial_setup",
    "router",
    "setup_status",
]
