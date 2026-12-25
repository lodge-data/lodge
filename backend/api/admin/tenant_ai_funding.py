"""System-admin setup of included AI models, budget, and funding credentials."""

import math
import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlmodel import select

from backend.api.auth import require_system_admin
from backend.api.deps import get_session
from backend.core.auth.base import AuthUser
from backend.core.llm.providers import KEYED_PROVIDER_NAMES, PROVIDERS
from backend.core.ops.audit_log import record_event
from backend.models.pipelines.llm_models import LLMModel
from backend.models.tenants.tenants import Tenant
from backend.modules.metering.ai_credits import (
    CreditGrantError,
    build_credit_policy,
    check_funding_change,
    credit_models,
    revoked_credit_policy,
)
from backend.modules.metering.ai_funding import funding_policy, funding_status
from backend.modules.metering.funding_keys import (
    FundingCredential,
    credential_status,
    save_credential,
)
from backend.modules.metering.policy import AIFundingPolicy
from backend.modules.tenants.settings import parse_settings, update_settings

router = APIRouter(prefix="/admin/tenants", tags=["admin", "tenant-config"])


class CreditGrant(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    provider: str = Field(min_length=1, max_length=64)
    model: str = Field(min_length=1, max_length=128)
    monthly_usd: float


class FundingSetup(BaseModel):
    model_config = ConfigDict(extra="forbid")

    policy: AIFundingPolicy
    credentials: list[FundingCredential] = Field(default_factory=list, max_length=6)


def _tenant(session, tenant_id, *, lock=False):
    query = select(Tenant).where(Tenant.id == tenant_id, Tenant.deleted_at.is_(None))
    tenant = session.exec(query.with_for_update() if lock else query).first()
    if tenant is None:
        raise HTTPException(status_code=404, detail="Tenant not found")
    return tenant


def _view(session, tenant_id):
    models = session.exec(select(LLMModel).where(LLMModel.enabled == True)).all()  # noqa: E712
    policy = funding_policy(session, tenant_id, allow_inactive=True)
    return {
        "policy": policy.model_dump() if policy else None,
        "usage": funding_status(session, tenant_id),
        "credit_models": credit_models(models),
        "credentials": credential_status(session, tenant_id),
        "providers": [
            {
                "id": name,
                "name": PROVIDERS[name].display_name,
                "default_api_base": PROVIDERS[name].default_api_base,
            }
            for name in KEYED_PROVIDER_NAMES
        ],
        "models": [
            {
                "provider": row.provider,
                "model": row.model_id,
                "name": row.display_name,
                "embedding": row.supports_embedding,
                "priced": row.input_price_per_1m is not None
                and (row.supports_embedding or row.output_price_per_1m is not None),
            }
            for row in models
            if row.provider in KEYED_PROVIDER_NAMES
        ],
    }


@router.get("/{tenant_id}/ai-funding")
def get_tenant_ai_funding(tenant_id: uuid.UUID, _user: AuthUser = Depends(require_system_admin)):
    with get_session() as session:
        _tenant(session, tenant_id)
        return _view(session, tenant_id)


@router.put("/{tenant_id}/ai-funding")
def put_tenant_ai_funding(
    tenant_id: uuid.UUID, body: FundingSetup, user: AuthUser = Depends(require_system_admin)
):
    with get_session() as session:
        tenant = _tenant(session, tenant_id, lock=True)
        if body.policy.included_models is None:
            raise HTTPException(
                status_code=422, detail="Choose the models included in this allowance"
            )
        providers = [item.provider for item in body.credentials]
        if len(providers) != len(set(providers)):
            raise HTTPException(
                status_code=422, detail="Each provider may have only one funding key"
            )
        models = {(row.provider, row.model_id): row for row in session.exec(select(LLMModel)).all()}
        for route in body.policy.included_models:
            model = models.get((route.provider, route.model))
            if model is None or not model.enabled or model.provider not in KEYED_PROVIDER_NAMES:
                raise HTTPException(status_code=422, detail="An included model is unavailable")
            prices = [model.input_price_per_1m]
            if not model.supports_embedding:
                prices.append(model.output_price_per_1m)
            if any(price is None or not math.isfinite(price) or price < 0 for price in prices):
                raise HTTPException(
                    status_code=422, detail="Included models need valid usage pricing"
                )
        try:
            check_funding_change(
                session,
                tenant_id,
                before=funding_policy(session, tenant_id, allow_inactive=True),
                after=body.policy,
            )
        except CreditGrantError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        try:
            with session.begin_nested():
                for credential in body.credentials:
                    save_credential(session, tenant_id, credential, user.user_id)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        _save_policy(
            session,
            tenant,
            body.policy,
            user=user,
            event_type="tenant.ai_funding.updated",
            extra_details={
                "credential_changes": [
                    {
                        "provider": item.provider,
                        "source": "deployment" if item.use_deployment_default else "dedicated",
                    }
                    for item in body.credentials
                ]
            },
        )
        return _view(session, tenant_id)


def _save_policy(
    session,
    tenant,
    policy: AIFundingPolicy,
    *,
    user: AuthUser,
    event_type: str,
    extra_details: dict | None = None,
):
    before = parse_settings(tenant.settings_json)
    update_settings(session, tenant.id, settings=before.model_copy(update={"ai_funding": policy}))
    record_event(
        session=session,
        event_type=event_type,
        actor=user,
        target_type="tenant",
        target_id=str(tenant.id),
        required=True,
        details={
            "before": before.ai_funding.model_dump() if before.ai_funding else None,
            "after": policy.model_dump(),
            **(extra_details or {}),
        },
    )


@router.put("/{tenant_id}/ai-credits")
def grant_tenant_ai_credits(
    tenant_id: uuid.UUID, body: CreditGrant, user: AuthUser = Depends(require_system_admin)
):
    """Lodge pays this tenant's AI on one model, up to ``monthly_usd`` a month."""
    with get_session() as session:
        tenant = _tenant(session, tenant_id, lock=True)
        try:
            policy = build_credit_policy(
                session,
                tenant_id,
                provider=body.provider,
                model=body.model,
                monthly_usd=body.monthly_usd,
                current=funding_policy(session, tenant_id, allow_inactive=True),
            )
        except CreditGrantError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        _save_policy(session, tenant, policy, user=user, event_type="tenant.ai_credits.granted")
        return _view(session, tenant_id)


@router.delete("/{tenant_id}/ai-credits")
def revoke_tenant_ai_credits(tenant_id: uuid.UUID, user: AuthUser = Depends(require_system_admin)):
    """Stop Lodge paying this tenant's AI; it runs on its own provider keys."""
    with get_session() as session:
        tenant = _tenant(session, tenant_id, lock=True)
        _save_policy(
            session,
            tenant,
            revoked_credit_policy(),
            user=user,
            event_type="tenant.ai_credits.revoked",
        )
        return _view(session, tenant_id)
