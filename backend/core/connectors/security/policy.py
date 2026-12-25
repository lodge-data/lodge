"""Organization limits that connection owners may narrow, never expand."""

import uuid

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict
from sqlmodel import Session

from backend.models.tenants.tenants import Tenant


class ConnectorPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")
    allow_personal: bool = True
    allow_sharing: bool = True
    allow_writes: bool = True
    allow_background: bool = True


def tenant_connector_policy(session: Session, tenant_id: uuid.UUID | None) -> ConnectorPolicy:
    if tenant_id is None:
        return ConnectorPolicy()
    tenant = session.get(Tenant, tenant_id)
    if tenant is None or tenant.status != "active":
        raise HTTPException(status_code=403, detail="Organization is not active.")
    return ConnectorPolicy.model_validate(
        (tenant.settings_json or {}).get("connector_policy") or {}
    )


def enforce_tenant_connector_policy(
    session: Session,
    tenant_id: uuid.UUID | None,
    *,
    audience: str,
    actions: list[str],
    background: bool,
) -> None:
    policy = tenant_connector_policy(session, tenant_id)
    if (
        (audience == "personal" and not policy.allow_personal)
        or (audience != "personal" and not policy.allow_sharing)
        or (any(action != "read" for action in actions) and not policy.allow_writes)
        or (background and not policy.allow_background)
    ):
        raise HTTPException(
            status_code=403, detail="This connection access is disabled by organization policy."
        )
