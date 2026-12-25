"""Admin API for per-tenant configuration overrides.

Two surfaces over the same operations, matching the system-admin auth boundary:

* **Self-service** (``/admin/tenant-config``, ``require_admin``): a tenant admin
  reads and sets overrides for their OWN tenant, resolved from the request's
  tenant context. No tenant id is accepted in the path -- a tenant admin can
  never address another tenant.
* **System override** (``/admin/tenants/{tenant_id}/config``,
  ``require_system_admin``): a system admin does the same for ANY tenant by id.

Both operate on the curated ``PER_TENANT_KEYS`` set only; infra settings stay in
the global system-config surface. Secret values (BYO provider keys) are write-
only: they are masked on read and never returned.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlmodel import Session

from backend.api.auth import require_system_admin
from backend.api.auth.tenant_capabilities import (
    require_administrator,
    require_tenant_capability,
)
from backend.api.deps import get_session, require_tenant_context
from backend.core.auth.base import AuthUser
from backend.core.settings.store import SECRET_KEYS
from backend.core.settings.tenant_store import (
    PER_TENANT_KEYS,
    SECRET_SET_SENTINEL,
    clear_tenant_override,
    is_per_tenant_key,
    list_tenant_overrides,
    resolve_setting,
    set_tenant_override,
)
from backend.models.tenants.tenants import Tenant
from backend.modules.metering.admission import lock_scope
from backend.modules.metering.ai_funding import AI_COST
from backend.modules.metering.customer_ai_setup import managed_override_problem
from backend.modules.tenants.settings import (
    get_effective_tenant_llm_budget_usd,
    parse_settings,
    update_settings,
)


class TenantConfigEntry(BaseModel):
    key: str
    is_secret: bool
    overridden: bool
    # Effective value the tenant runs with. For secrets this is the masked
    # sentinel when an override is set, else None -- plaintext is never returned.
    value: object | None


class TenantConfigView(BaseModel):
    entries: list[TenantConfigEntry]
    # The tenant's own budget (None = inherit the deployment default) and the
    # resolved effective budget (0.0 = uncapped).
    llm_budget_usd: float | None
    effective_llm_budget_usd: float


class SetOverrideBody(BaseModel):
    value: object


class SetBudgetBody(BaseModel):
    # None clears the tenant's own budget (fall back to the deployment default).
    llm_budget_usd: float | None = Field(default=None, ge=0)


def _view(session: Session, tenant_id: uuid.UUID) -> TenantConfigView:
    overrides = list_tenant_overrides(session, tenant_id)
    entries: list[TenantConfigEntry] = []
    for key in sorted(PER_TENANT_KEYS):
        is_secret = key in SECRET_KEYS
        overridden = key in overrides
        if is_secret:
            value: object | None = SECRET_SET_SENTINEL if overridden else None
        else:
            value = resolve_setting(session, key, tenant_id)
        entries.append(
            TenantConfigEntry(key=key, is_secret=is_secret, overridden=overridden, value=value)
        )
    tenant = session.get(Tenant, tenant_id)
    own_budget = None
    if tenant is not None:
        own_budget = parse_settings(tenant.settings_json).max_monthly_cost_usd
    return TenantConfigView(
        entries=entries,
        llm_budget_usd=own_budget,
        effective_llm_budget_usd=get_effective_tenant_llm_budget_usd(session, tenant_id),
    )


def _set_override(
    session: Session, tenant_id: uuid.UUID, key: str, value: object, actor: str | None
) -> None:
    if not is_per_tenant_key(key):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"'{key}' is not a per-tenant configurable setting",
        )
    _refuse_managed_override(session, tenant_id, key, value)
    try:
        set_tenant_override(session, tenant_id, key, value, updated_by=actor)
    except (ValueError, TypeError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


def _clear_override(session: Session, tenant_id: uuid.UUID, key: str) -> None:
    if not is_per_tenant_key(key):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"'{key}' is not a per-tenant configurable setting",
        )
    _refuse_managed_override(session, tenant_id, key, None)
    clear_tenant_override(session, tenant_id, key)


def _refuse_managed_override(
    session: Session, tenant_id: uuid.UUID, key: str, value: object | None
) -> None:
    """Keep raw override writes from skipping AI settings' key tests and lock.

    The embedding model write takes the tenant's AI-cost lock first, the lock
    embedding admission takes, so the locked check and the write cannot be
    split by a new embedding call.
    """
    if key == "openai_embedding_model":
        lock_scope(session, tenant_id, AI_COST)
    problem = managed_override_problem(session, tenant_id, key, value=value)
    if problem is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=problem)


def _set_budget(session: Session, tenant_id: uuid.UUID, budget: float | None) -> None:
    tenant = session.get(Tenant, tenant_id)
    if tenant is None or tenant.deleted_at is not None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="tenant not found")
    current = parse_settings(tenant.settings_json)
    updated = current.model_copy(update={"max_monthly_cost_usd": budget})
    update_settings(session, tenant_id, settings=updated)
    session.commit()


# --- Self-service: the caller's own tenant --------------------------------


def _require_administrator_for_provider_routing(user: AuthUser, key: str) -> None:
    """Model provider keys and endpoints decide where the tenant's model traffic
    goes: every agent and extraction call over every project's content. Pointing
    an ``*_api_base`` at a server you control reads all of it."""
    if key.startswith("provider_"):
        require_administrator(user, action="change model provider keys or endpoints")


self_router = APIRouter(prefix="/admin/tenant-config", tags=["admin", "tenant-config"])


@self_router.get("", response_model=TenantConfigView)
def get_my_tenant_config(
    _user: AuthUser = Depends(require_tenant_capability("tenant.settings.read")),
    tenant_id: uuid.UUID = Depends(require_tenant_context),
) -> TenantConfigView:
    with get_session() as session:
        return _view(session, tenant_id)


@self_router.put("/llm-budget", response_model=TenantConfigView)
def put_my_tenant_budget(
    body: SetBudgetBody,
    _user: AuthUser = Depends(require_tenant_capability("tenant.settings.write")),
    tenant_id: uuid.UUID = Depends(require_tenant_context),
) -> TenantConfigView:
    with get_session() as session:
        _set_budget(session, tenant_id, body.llm_budget_usd)
        return _view(session, tenant_id)


@self_router.put("/{key}", response_model=TenantConfigView)
def put_my_tenant_override(
    key: str,
    body: SetOverrideBody,
    user: AuthUser = Depends(require_tenant_capability("tenant.settings.write")),
    tenant_id: uuid.UUID = Depends(require_tenant_context),
) -> TenantConfigView:
    _require_administrator_for_provider_routing(user, key)
    with get_session() as session:
        _set_override(session, tenant_id, key, body.value, str(getattr(user, "id", "") or ""))
        return _view(session, tenant_id)


@self_router.delete("/{key}", response_model=TenantConfigView)
def delete_my_tenant_override(
    key: str,
    user: AuthUser = Depends(require_tenant_capability("tenant.settings.write")),
    tenant_id: uuid.UUID = Depends(require_tenant_context),
) -> TenantConfigView:
    _require_administrator_for_provider_routing(user, key)
    with get_session() as session:
        _clear_override(session, tenant_id, key)
        return _view(session, tenant_id)


# --- System override: any tenant by id ------------------------------------

admin_router = APIRouter(prefix="/admin/tenants", tags=["admin", "tenant-config"])


@admin_router.get("/{tenant_id}/config", response_model=TenantConfigView)
def get_tenant_config(
    tenant_id: uuid.UUID,
    _user: AuthUser = Depends(require_system_admin),
) -> TenantConfigView:
    with get_session() as session:
        return _view(session, tenant_id)


@admin_router.put("/{tenant_id}/config/llm-budget", response_model=TenantConfigView)
def put_tenant_budget(
    tenant_id: uuid.UUID,
    body: SetBudgetBody,
    _user: AuthUser = Depends(require_system_admin),
) -> TenantConfigView:
    with get_session() as session:
        _set_budget(session, tenant_id, body.llm_budget_usd)
        return _view(session, tenant_id)


@admin_router.put("/{tenant_id}/config/{key}", response_model=TenantConfigView)
def put_tenant_override(
    tenant_id: uuid.UUID,
    key: str,
    body: SetOverrideBody,
    user: AuthUser = Depends(require_system_admin),
) -> TenantConfigView:
    with get_session() as session:
        _set_override(session, tenant_id, key, body.value, str(getattr(user, "id", "") or ""))
        return _view(session, tenant_id)


@admin_router.delete("/{tenant_id}/config/{key}", response_model=TenantConfigView)
def delete_tenant_override(
    tenant_id: uuid.UUID,
    key: str,
    _user: AuthUser = Depends(require_system_admin),
) -> TenantConfigView:
    with get_session() as session:
        _clear_override(session, tenant_id, key)
        return _view(session, tenant_id)
