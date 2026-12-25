"""Connect the caller's tenant to its own AI providers.

Self-service only: the tenant comes from the request context, never from the
path. Saving a provider key decides where every model call over the tenant's
content goes, so writes require an administrator, as for ``provider_*``
overrides on ``/admin/tenant-config``.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from backend.api.auth.tenant_capabilities import require_administrator, require_tenant_capability
from backend.api.deps import get_session, require_tenant_context
from backend.core.auth.base import AuthUser
from backend.modules.metering.customer_ai import AI_SETTINGS_PATH, AINotConfiguredError
from backend.modules.metering.customer_ai_setup import (
    AISetupError,
    SetupChoice,
    save_agent,
    save_embedding,
    setup_status,
)

# Plain ``def`` routes: saving runs a live provider call of up to 15 seconds,
# which must not block the event loop.
router = APIRouter(prefix="/admin/ai-setup", tags=["admin", "ai-setup"])


class ConnectBody(BaseModel):
    provider: str = Field(min_length=1, max_length=64)
    model: str = Field(min_length=1, max_length=256)
    # Omitted: reuse the key and endpoint already saved for this provider.
    api_key: str | None = Field(default=None, max_length=4096)
    api_base: str | None = Field(default=None, max_length=2048)

    def choice(self) -> SetupChoice:
        return SetupChoice(self.provider, self.model, self.api_key, self.api_base)


@router.get("")
def get_ai_setup(
    _user: AuthUser = Depends(require_tenant_capability("tenant.settings.read")),
    tenant_id: uuid.UUID = Depends(require_tenant_context),
) -> dict:
    with get_session() as session:
        return setup_status(session, tenant_id)


@router.put("/agent")
def connect_agent_model(
    body: ConnectBody,
    user: AuthUser = Depends(require_tenant_capability("tenant.settings.write")),
    tenant_id: uuid.UUID = Depends(require_tenant_context),
) -> dict:
    require_administrator(user, action="connect an AI provider")
    return _save(save_agent, body, user, tenant_id)


@router.put("/embedding")
def connect_embedding_model(
    body: ConnectBody,
    user: AuthUser = Depends(require_tenant_capability("tenant.settings.write")),
    tenant_id: uuid.UUID = Depends(require_tenant_context),
) -> dict:
    require_administrator(user, action="connect an embedding provider")
    return _save(save_embedding, body, user, tenant_id)


def _save(saver, body: ConnectBody, user: AuthUser, tenant_id: uuid.UUID) -> dict:
    with get_session() as session:
        try:
            saver(session, tenant_id, body.choice(), updated_by=str(user.user_id))
        except AISetupError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        session.commit()
        return setup_status(session, tenant_id)


def register_ai_not_configured_refusal(app: FastAPI) -> None:
    """Answer AI a customer-only workspace has not connected with 409.

    409 rather than 429: nothing is exhausted and retrying will not help. The
    client opens AI settings from ``code`` and ``settings_path``.
    """

    @app.exception_handler(AINotConfiguredError)
    async def _not_configured(_request: Request, exc: AINotConfiguredError) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={
                "detail": {
                    "code": exc.code,
                    "message": exc.detail,
                    "capability": exc.capability,
                    "settings_path": AI_SETTINGS_PATH,
                }
            },
        )
