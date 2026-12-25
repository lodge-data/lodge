"""Select and persist the payer before each AI request."""

from __future__ import annotations

import math
import uuid
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from decimal import ROUND_CEILING, Decimal
from typing import Any, Literal

from sqlalchemy import func, tuple_
from sqlmodel import Session, col, select

from backend.core.llm.config import AgentConfig, agent_client_type
from backend.core.llm.providers import PROVIDERS, is_safe_provider_url, platform_credentials
from backend.core.llm.registry_store import find_by_provider_and_id
from backend.core.settings.tenant_store import get_tenant_override
from backend.models.pipelines.llm_models import LLMModel
from backend.models.tenants.tenants import Tenant
from backend.models.usage.admissions import UsageAdmission
from backend.modules.metering.admission import (
    AdmissionRefused,
    committed_usage,
    lock_scope,
    reserve,
    settle,
)
from backend.modules.metering.customer_ai import (
    AI_NOT_CONFIGURED,
    is_customer_only,
    tenant_model_reference,
)
from backend.modules.metering.policy import AIFundingPolicy

AI_COST = "ai_cost_microusd"
#: The refusal reason when a Free organization used this month's included AI
#: and has no key of its own to take over.
FREE_AI_LIMIT_REACHED = "free_ai_limit_reached"
#: The same refusal for an organization on a cardless Growth trial.
TRIAL_AI_LIMIT_REACHED = "trial_ai_limit_reached"
#: Refusals the organization lifts with its own key or an upgrade.
HARD_AI_LIMITS: frozenset[str] = frozenset({FREE_AI_LIMIT_REACHED, TRIAL_AI_LIMIT_REACHED})


def microusd(value: float | Decimal) -> int:
    return int((Decimal(str(value)) * 1_000_000).to_integral_value(rounding=ROUND_CEILING))


def month_start() -> datetime:
    now = datetime.now(timezone.utc)
    return datetime(now.year, now.month, 1, tzinfo=timezone.utc)


def _included_usage(session: Session, tenant_id: uuid.UUID, since: datetime) -> tuple[int, int]:
    """Keep this month's earlier spend when an operator enables included funding."""
    from backend.models.usage.token_usage import TokenUsage

    used, pending = committed_usage(session, tenant_id=tenant_id, metric=AI_COST, since=since)
    legacy_cost = session.exec(
        select(func.coalesce(func.sum(func.greatest(TokenUsage.total_cost_usd, 0)), 0)).where(
            TokenUsage.tenant_id == tenant_id,
            TokenUsage.created_at >= since,
            TokenUsage.payer == "lodge",
            col(TokenUsage.admission_id).is_(None),
        )
    ).one()
    return used + microusd(legacy_cost), pending


def funding_policy(
    session: Session, tenant_id: uuid.UUID | None, *, allow_inactive: bool = False
) -> AIFundingPolicy | None:
    if tenant_id is None:
        return None
    from backend.config import settings
    from backend.core.settings.store import refresh_overrides_if_stale

    refresh_overrides_if_stale(session)
    tenant = session.get(Tenant, tenant_id)
    if tenant is None or (tenant.status != "active" and not allow_inactive):
        raise AdmissionRefused(AI_COST, "tenant_unavailable")
    raw = (tenant.settings_json or {}).get("ai_funding")
    if raw is None:
        raw = settings.default_tenant_ai_funding
    return AIFundingPolicy.model_validate(raw) if raw is not None else None


@dataclass(frozen=True)
class FundedCall:
    admission_id: uuid.UUID
    tenant_id: uuid.UUID
    payer: str
    agent: AgentConfig


def admit_ai_call(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID | None,
    agent: AgentConfig,
    purpose: str = "chat",
    requests: int = 1,
    requires_tools: bool = False,
) -> FundedCall | None:
    policy = funding_policy(session, tenant_id)
    if policy is None:
        return None
    from backend.core.ops.spend_gate import _assert_usd_budgets

    _assert_usd_budgets(session, tenant_id=None, user_id=agent.user_id)
    if requests < 1:
        raise ValueError("AI request count must be positive")
    is_embedding = purpose in {"embedding", "embedding_batch"}
    lock_scope(session, tenant_id, AI_COST)
    since = month_start()
    used, pending = _included_usage(session, tenant_id, since)
    estimate = microusd(policy.request_reservation_usd) * requests
    limit = microusd(policy.included_monthly_usd)
    remaining = max(0, limit - used - pending)
    # Billed overage keeps Lodge paying the provider past the included amount;
    # the monthly invoice charges the excess at recorded cost.
    customer_only = policy.mode == "customer_only"
    if customer_only:
        included = billed = False
    else:
        included = _covers(policy, agent.provider, agent.model)
        billed = included and policy.after_allowance == "bill"
    payer = "lodge" if included and (remaining or billed) else "customer"
    tenant = session.get(Tenant, tenant_id)
    if payer == "lodge" and policy.agent_model is not None and not _plan_admits_lodge_ai(tenant):
        raise AdmissionRefused(AI_COST, "inactive_subscription")
    if payer == "lodge" and not billed:
        estimate = min(estimate, remaining)
    # The tenant's own chat model replaces the pinned included model once the
    # included amount is used up and its key takes over.
    takeover = (
        payer == "customer" and included and policy.agent_model is not None and not is_embedding
    )
    if payer == "customer":
        if included and policy.after_allowance != "customer_key":
            raise AdmissionRefused(AI_COST, included_exhausted_reason(tenant))
        if customer_only:
            provider, model_id = (
                (agent.provider, agent.model)
                if is_embedding
                else _customer_chat_route(session, tenant_id)
            )
            if is_embedding:
                _refuse_stale_embedding_model(session, tenant_id, provider, model_id)
        elif takeover:
            provider, model_id = _customer_takeover_route(session, tenant_id, policy, tenant)
        else:
            preserve_model = is_embedding or policy.included_models is not None
            provider = agent.provider if preserve_model else str(policy.customer_provider)
            model_id = agent.model if preserve_model else str(policy.customer_model)
    else:
        provider, model_id = agent.provider, agent.model
    model = session.exec(
        select(LLMModel).where(
            LLMModel.provider == provider,
            LLMModel.model_id == model_id,
        )
    ).first()
    if (
        model is None
        or not model.enabled
        or (is_embedding and not model.supports_embedding)
        or (requires_tools and not model.supports_tools)
    ):
        raise AdmissionRefused(
            AI_COST,
            AI_NOT_CONFIGURED if customer_only else "funded_model_unavailable",
        )
    for price in (
        model.input_price_per_1m,
        model.output_price_per_1m,
        model.cached_input_price_per_1m,
    ):
        if price is not None and (not math.isfinite(price) or price < 0):
            raise AdmissionRefused(AI_COST, "model_pricing_invalid")
    if agent.supports_vision and not model.supports_vision and not takeover:
        raise AdmissionRefused(
            AI_COST,
            AI_NOT_CONFIGURED if customer_only else "funded_model_missing_vision",
        )
    if payer == "lodge" and (
        model.input_price_per_1m is None or (not is_embedding and model.output_price_per_1m is None)
    ):
        raise AdmissionRefused(AI_COST, "model_pricing_unknown")
    try:
        key, base = funding_credentials(session, tenant_id, payer, provider)
    except AdmissionRefused as exc:
        if (
            payer == "customer"
            and included
            and exc.reason == PAYER_CREDENTIALS_UNAVAILABLE
            and included_exhausted_reason(tenant) in HARD_AI_LIMITS
        ):
            # The monthly AI of Free (or a Growth trial) ran out and no key of
            # the tenant's own can take over.
            raise AdmissionRefused(AI_COST, included_exhausted_reason(tenant)) from exc
        if (
            payer == "customer"
            and not included
            and not customer_only
            and not is_embedding
            and exc.reason == PAYER_CREDENTIALS_UNAVAILABLE
        ):
            raise AdmissionRefused(AI_COST, MODEL_NOT_INCLUDED) from exc
        raise
    row = reserve(
        session,
        tenant_id=tenant_id,
        metric=AI_COST,
        quantity=estimate,
        limit=limit if payer == "lodge" and not billed else None,
        since=since,
        operation_id=uuid.uuid4(),
        project_id=project_id,
        payer=payer,
        details={
            "provider": provider,
            "model": model_id,
            "user_id": str(agent.user_id) if agent.user_id else None,
            "conversation_id": str(agent.conversation_id) if agent.conversation_id else None,
            "input_price_per_1m": (
                model.input_price_per_1m / 2
                if purpose == "embedding_batch"
                and provider == "openai"
                and model.input_price_per_1m is not None
                else model.input_price_per_1m
            ),
            "purpose": purpose,
            "requests": requests,
            "output_price_per_1m": 0 if is_embedding else model.output_price_per_1m,
            "cached_input_price_per_1m": model.cached_input_price_per_1m,
        },
    )
    resolved = replace(
        agent,
        api_key=str(key),
        base_url=str(base) if base else None,
        provider=provider,
        model=model_id,
        client_type=agent_client_type(model),
        supports_reasoning=model.supports_reasoning,
        supports_vision=model.supports_vision,
    )
    return FundedCall(row.id, tenant_id, payer, resolved)


def _plan_admits_lodge_ai(tenant: Tenant | None) -> bool:
    """Whether the tenant's plan lets Lodge pay for its included AI right now.

    A paid self-serve plan needs a subscription in good standing and a card on
    file. Free and a cardless Growth trial need neither, only an organization
    in good standing. Any other plan is a managed organization whose funding
    an operator set.
    """
    if tenant is None:
        return False
    if tenant.plan == "free":
        return tenant.billing_state == "active"
    if tenant.on_growth_trial:
        return True
    if tenant.plan in ("starter", "growth"):
        return tenant.billing_state in ("trialing", "active") and bool(tenant.card_fingerprint)
    return True


def included_exhausted_reason(tenant: Tenant | None) -> str:
    """The refusal reason once the included AI is used up and nothing else can pay.

    A Free organization is told it can connect its own key or upgrade
    (``free_ai_limit_reached``), and so is one on a cardless Growth trial
    (``trial_ai_limit_reached``, worded for the trial); anyone else that the
    allowance is exhausted.
    """
    if tenant is not None and tenant.plan == "free":
        return FREE_AI_LIMIT_REACHED
    if tenant is not None and tenant.on_growth_trial:
        return TRIAL_AI_LIMIT_REACHED
    return "allowance_exhausted"


def _customer_takeover_route(
    session: Session, tenant_id: uuid.UUID, policy: AIFundingPolicy, tenant: Tenant | None
) -> tuple[str, str]:
    """The tenant's own chat model and provider once its included AI is used up.

    The model chosen in AI setup comes first, then the one the funding policy
    names. Without a model and a saved key for its provider the tenant has
    nothing to take over with: a Free or Growth trial organization is refused
    as out of its AI, any other as missing the payer's credentials.
    """
    reference = tenant_model_reference(session, tenant_id, "agent_model")
    provider, separator, model_id = reference.partition(":")
    if not (separator and provider in PROVIDERS and model_id):
        provider, model_id = policy.customer_provider or "", policy.customer_model or ""
    if not model_id or not _tenant_has_key(session, tenant_id, provider):
        reason = included_exhausted_reason(tenant)
        if reason not in HARD_AI_LIMITS:
            reason = PAYER_CREDENTIALS_UNAVAILABLE
        raise AdmissionRefused(AI_COST, reason)
    return provider, model_id


def funding_credentials(session: Session, tenant_id: uuid.UUID, payer: str, provider: str):
    spec = PROVIDERS.get(provider)
    if spec is None:
        raise AdmissionRefused(AI_COST, "funded_provider_unavailable")
    if payer == "customer":
        key = get_tenant_override(session, tenant_id, spec.api_key_setting)
        base = (
            get_tenant_override(session, tenant_id, spec.api_base_setting) or spec.default_api_base
        )
    else:
        # Never send a platform key to a tenant-supplied URL.
        from backend.modules.metering.funding_keys import dedicated_credentials

        dedicated = dedicated_credentials(session, tenant_id, provider)
        key, base = dedicated if dedicated is not None else platform_credentials(provider)
    if not key:
        reason = (
            AI_NOT_CONFIGURED
            if payer == "customer" and is_customer_only(session, tenant_id)
            else PAYER_CREDENTIALS_UNAVAILABLE
        )
        raise AdmissionRefused(AI_COST, reason)
    if provider != "chatgpt_codex":
        if (
            not base
            or not str(base).startswith("https://")
            or not is_safe_provider_url(provider, str(base))[0]
        ):
            raise AdmissionRefused(AI_COST, "payer_endpoint_unavailable")
    return str(key), str(base) if base else None


# Admission refusals this module raises by name.
PAYER_CREDENTIALS_UNAVAILABLE = "payer_credentials_unavailable"
# A chat model outside the tenant's included list, with no key of its own to pay.
MODEL_NOT_INCLUDED = "model_not_included"


# How a chat run on one model is paid for one tenant, as the model picker shows it.
ModelFunding = Literal["included", "own_key", "unavailable"]
FUNDING_INCLUDED: ModelFunding = "included"
FUNDING_OWN_KEY: ModelFunding = "own_key"
FUNDING_UNAVAILABLE: ModelFunding = "unavailable"


def _tenant_has_key(session: Session, tenant_id: uuid.UUID, provider: str) -> bool:
    spec = PROVIDERS.get(provider)
    return spec is not None and bool(get_tenant_override(session, tenant_id, spec.api_key_setting))


def _covers(policy: AIFundingPolicy, provider: str, model_id: str) -> bool:
    return policy.included_models is None or any(
        item.provider == provider and item.model == model_id for item in policy.included_models
    )


class ChatFunding:
    """Who pays for a chat run on each model in one tenant, decided like admission.

    ``included`` when Lodge's credits pay (or the tenant has no funding policy,
    so the deployment pays as it always has), ``own_key`` when only the tenant's
    own provider key can, ``unavailable`` when nothing can. Built once per
    request: the policy, the month's included usage and each provider's
    credentials are looked up once, however many models are asked about.
    """

    def __init__(self, session: Session, tenant_id: uuid.UUID | None) -> None:
        self._session = session
        self._tenant_id = tenant_id
        self.policy = (
            funding_policy(session, tenant_id, allow_inactive=True)
            if tenant_id is not None
            else None
        )
        self._lodge_pays: dict[str, bool] = {}
        self._own_key: dict[str, bool] = {}
        self._allowance_left: bool | None = None

    def of(self, provider: str, model_id: str) -> ModelFunding:
        policy, tenant_id = self.policy, self._tenant_id
        if policy is None or tenant_id is None:
            return FUNDING_INCLUDED
        if policy.mode == "customer_only":
            chosen = tenant_model_reference(self._session, tenant_id, "agent_model")
            if chosen == f"{provider}:{model_id}" and self._has_own_key(provider):
                return FUNDING_OWN_KEY
            return FUNDING_UNAVAILABLE
        if not _covers(policy, provider, model_id):
            return self._paid_by_own_key(provider)
        if policy.after_allowance != "bill" and not self._has_allowance_left():
            # The month's included AI is used up: admission pauses the tenant
            # or hands the run to its own key.
            if policy.after_allowance == "customer_key":
                return self._paid_by_own_key(provider)
            return FUNDING_UNAVAILABLE
        return FUNDING_INCLUDED if self._lodge_can_pay(provider) else FUNDING_UNAVAILABLE

    def covered_rows(self) -> list[LLMModel]:
        """The enabled, tool-capable chat models the included list names, in its order."""
        if self.policy is None or not self.policy.included_models:
            return []
        wanted = [(item.provider, item.model) for item in self.policy.included_models]
        rows = self._session.exec(
            select(LLMModel).where(tuple_(LLMModel.provider, LLMModel.model_id).in_(wanted))
        ).all()
        by_key = {(row.provider, row.model_id): row for row in rows}
        return [
            row
            for row in (by_key.get(key) for key in wanted)
            if row is not None and row.enabled and row.supports_tools and not row.supports_embedding
        ]

    def uncovered_message(self, provider: str, model_id: str) -> str:
        """Why a chat model outside the tenant's Lodge credits was refused, and what to do."""
        spec = PROVIDERS.get(provider)
        provider_name = spec.display_name if spec is not None else provider
        row = find_by_provider_and_id(self._session, provider, model_id)
        model_name = row.display_name if row is not None and row.display_name else model_id
        covered = [row.display_name or row.model_id for row in self.covered_rows()]
        switch = (
            f"Switch to {' or '.join(covered)} in the model picker, or connect"
            if covered
            else "Connect"
        )
        return (
            f"{model_name} is not covered by this organization's Lodge AI credits, and no "
            f"{provider_name} key is connected. {switch} your own {provider_name} key in "
            "AI settings."
        )

    def _paid_by_own_key(self, provider: str) -> ModelFunding:
        return FUNDING_OWN_KEY if self._has_own_key(provider) else FUNDING_UNAVAILABLE

    def _has_own_key(self, provider: str) -> bool:
        if provider not in self._own_key:
            assert self._tenant_id is not None
            self._own_key[provider] = _tenant_has_key(self._session, self._tenant_id, provider)
        return self._own_key[provider]

    def _lodge_can_pay(self, provider: str) -> bool:
        if provider not in self._lodge_pays:
            assert self._tenant_id is not None
            try:
                funding_credentials(self._session, self._tenant_id, "lodge", provider)
            except AdmissionRefused:
                self._lodge_pays[provider] = False
            else:
                self._lodge_pays[provider] = True
        return self._lodge_pays[provider]

    def _has_allowance_left(self) -> bool:
        if self._allowance_left is None:
            assert self.policy is not None and self._tenant_id is not None
            used, pending = _included_usage(self._session, self._tenant_id, month_start())
            self._allowance_left = microusd(self.policy.included_monthly_usd) > used + pending
        return self._allowance_left


def _refuse_stale_embedding_model(
    session: Session, tenant_id: uuid.UUID, provider: str, model_id: str
) -> None:
    """Refuse an embedding call resolved before the tenant changed its model.

    Runs under the AI-cost lock that AI settings also takes before changing the
    embedding model, so a call either reserves before the change (and the change
    is then refused as locked) or sees the new model here.
    """
    current = tenant_model_reference(session, tenant_id, "openai_embedding_model")
    if current and current != f"{provider}:{model_id}":
        raise AdmissionRefused(AI_COST, "embedding_model_changed")


def _customer_chat_route(session: Session, tenant_id: uuid.UUID) -> tuple[str, str]:
    """The provider and model a customer-only tenant chose for chat work.

    Chat clients built from a deployment default (for example search answer
    generation) still run on the tenant's own model and key.
    """
    reference = tenant_model_reference(session, tenant_id, "agent_model")
    provider, separator, model_id = reference.partition(":")
    if not separator or provider not in PROVIDERS or not model_id:
        raise AdmissionRefused(AI_COST, AI_NOT_CONFIGURED)
    return provider, model_id


def admit_ai_continuation(session: Session, parent: FundedCall, *, purpose: str) -> FundedCall:
    """Account for internal work required to finish an already accepted model turn.

    Native compaction contains payer-bound opaque state. Its credentials must
    remain identical to the parent request, even if that accepted turn overruns.
    """
    source = session.exec(
        select(UsageAdmission).where(
            UsageAdmission.id == parent.admission_id,
            UsageAdmission.tenant_id == parent.tenant_id,
        )
    ).one()
    row = reserve(
        session,
        tenant_id=parent.tenant_id,
        project_id=uuid.UUID(source.details["project_id"])
        if source.details.get("project_id")
        else None,
        metric=AI_COST,
        quantity=source.reserved,
        limit=None,
        since=month_start(),
        operation_id=uuid.uuid4(),
        payer=parent.payer,
        details={**source.details, "parent_admission_id": str(source.id), "purpose": purpose},
    )
    return FundedCall(row.id, parent.tenant_id, parent.payer, parent.agent)


def settle_ai_call(
    session: Session,
    call: FundedCall,
    usage: dict[str, Any] | None,
    *,
    failed: bool = False,
) -> None:
    row = session.exec(
        select(UsageAdmission).where(
            UsageAdmission.id == call.admission_id,
            UsageAdmission.tenant_id == call.tenant_id,
        )
    ).one()
    actual = None
    if (
        usage is not None
        and ("prompt_tokens" in usage or "input_tokens" in usage)
        and ("completion_tokens" in usage or "output_tokens" in usage)
    ):
        input_tokens = int(usage.get("prompt_tokens", usage.get("input_tokens", 0)))
        output_tokens = int(usage.get("completion_tokens", usage.get("output_tokens", 0)))
        cached_details = usage.get("prompt_tokens_details", usage.get("input_tokens_details")) or {}
        cached = int(cached_details.get("cached_tokens", 0))
        if min(input_tokens, output_tokens, cached) < 0 or cached > input_tokens:
            raise ValueError("Provider returned invalid token usage")
        prices = row.details
        if (
            prices.get("input_price_per_1m") is not None
            and prices.get("output_price_per_1m") is not None
        ):
            rate_in = Decimal(str(prices["input_price_per_1m"]))
            rate_out = Decimal(str(prices["output_price_per_1m"]))
            cached_price = prices.get("cached_input_price_per_1m")
            cached_rate = Decimal(str(rate_in if cached_price is None else cached_price))
            actual = int(
                (
                    (input_tokens - cached) * rate_in
                    + cached * cached_rate
                    + output_tokens * rate_out
                ).to_integral_value(rounding=ROUND_CEILING)
            )
    settle(
        session,
        admission_id=call.admission_id,
        tenant_id=call.tenant_id,
        actual=actual,
        failed=failed,
    )
    if usage is not None:
        row.details = {**row.details, "usage": usage, "pricing_known": actual is not None}
        session.add(row)
    if usage is not None and actual is not None:
        from backend.models.usage.token_usage import TokenUsage
        from backend.modules.metering import record_usage

        existing = session.exec(
            select(TokenUsage.id).where(
                TokenUsage.admission_id == row.id,
            )
        ).first()
        if existing is None:
            session.add(
                TokenUsage(
                    tenant_id=call.tenant_id,
                    admission_id=row.id,
                    user_id=uuid.UUID(row.details["user_id"])
                    if row.details.get("user_id")
                    else None,
                    conversation_id=uuid.UUID(row.details["conversation_id"])
                    if row.details.get("conversation_id")
                    else None,
                    payer=call.payer,
                    provider=row.details["provider"],
                    model_id=row.details["model"],
                    input_tokens=input_tokens,
                    output_tokens=output_tokens,
                    cached_input_tokens=cached,
                    input_cost_usd=float(
                        ((input_tokens - cached) * rate_in + cached * cached_rate) / 1_000_000
                    ),
                    output_cost_usd=float(output_tokens * rate_out / 1_000_000),
                    total_cost_usd=actual / 1_000_000,
                )
            )
            for metric, quantity in (
                ("llm_tokens_input", input_tokens),
                ("llm_tokens_output", output_tokens),
            ):
                record_usage(
                    session,
                    tenant_id=call.tenant_id,
                    project_id=uuid.UUID(row.details["project_id"])
                    if row.details.get("project_id")
                    else None,
                    user_id=uuid.UUID(row.details["user_id"])
                    if row.details.get("user_id")
                    else None,
                    metric=metric,
                    quantity=quantity,
                    details={
                        "provider": row.details["provider"],
                        "model_id": row.details["model"],
                        "payer": call.payer,
                        "admission_id": str(row.id),
                    },
                )


def funding_status(session: Session, tenant_id: uuid.UUID) -> dict[str, Any] | None:
    policy = funding_policy(session, tenant_id, allow_inactive=True)
    if policy is None:
        return None
    used, pending = _included_usage(session, tenant_id, month_start())
    customer, customer_pending = committed_usage(
        session,
        tenant_id=tenant_id,
        metric=AI_COST,
        since=month_start(),
        payer="customer",
    )
    remaining = max(0, microusd(policy.included_monthly_usd) - used - pending)
    return {
        "included_usd": policy.included_monthly_usd,
        "consumed_usd": used / 1_000_000,
        "pending_usd": pending / 1_000_000,
        "remaining_usd": remaining / 1_000_000,
        "customer_usd": customer / 1_000_000,
        "customer_pending_usd": customer_pending / 1_000_000,
        "next_payer": "customer"
        if policy.included_models == []
        else "lodge"
        if remaining > 0 or policy.after_allowance == "bill"
        else "customer"
        if policy.after_allowance == "customer_key"
        else "paused",
    }
