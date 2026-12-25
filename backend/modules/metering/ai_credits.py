"""AI credits: Lodge pays a tenant's AI up to a monthly amount on one chosen model.

A grant writes an ordinary :class:`AIFundingPolicy`. It includes the chosen
chat model and the deployment embedding model, and pins every AI workload to
the chat model, so a tenant with no keys of its own (a consultant trying the
product, say) can use all of Lodge until the credits run out. When they do,
included work pauses until the first of the next month.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable

from sqlmodel import Session

from backend.core.embeddings.tenant_routing import deployment_embedding_config
from backend.core.llm.providers import KEYED_PROVIDER_NAMES, PROVIDERS, platform_credentials
from backend.core.llm.registry_store import find_by_provider_and_id
from backend.models.pipelines.llm_models import LLMModel
from backend.modules.metering.admission import lock_scope
from backend.modules.metering.ai_funding import AI_COST
from backend.modules.metering.customer_ai_setup import embedding_model_locked
from backend.modules.metering.policy import AIFundingPolicy, IncludedAIModel
from backend.modules.metering.presets import CUSTOMER_ONLY_AI

MAX_MONTHLY_CREDIT_USD = 10_000.0


class CreditGrantError(ValueError):
    """The funding change cannot be made as asked; the message says why."""


def _credit_model_problem(row: LLMModel | None) -> str | None:
    """Why this model cannot carry every workload of a tenant, or None when it can."""
    if row is None or not row.enabled:
        return "This model is not available."
    if row.provider not in KEYED_PROVIDER_NAMES:
        return "Credits need a model Lodge reaches with its own API key."
    if row.supports_embedding or not row.supports_tools or not row.supports_vision:
        return "Credits need a chat model that supports tools and images."
    if row.input_price_per_1m is None or row.output_price_per_1m is None:
        return "Credits need a model with input and output prices."
    if not platform_credentials(row.provider)[0]:
        return "Lodge has no API key for this provider. Add one in AI settings."
    return None


def check_credit_models(session: Session, *, provider: str, model: str) -> None:
    """Validate the same routes as a grant, before a tenant exists."""
    from backend.core.settings.store import refresh_overrides_if_stale

    refresh_overrides_if_stale(session)
    problem = _credit_model_problem(find_by_provider_and_id(session, provider, model))
    if problem is not None:
        raise CreditGrantError(problem)
    _deployment_embedding_route(session)


def check_funding_change(
    session: Session,
    tenant_id: uuid.UUID,
    *,
    before: AIFundingPolicy | None,
    after: AIFundingPolicy,
) -> None:
    """Refuse a funding change that would leave the tenant's AI broken.

    Shared by the one-step grant and the full funding setup, so both paths
    move a tenant from customer-only to Lodge-funded AI the same safe way.
    """
    if after.agent_model is not None:
        pinned = find_by_provider_and_id(
            session, after.agent_model.provider, after.agent_model.model
        )
        problem = _credit_model_problem(pinned)
        if problem is not None:
            raise CreditGrantError(problem)
    if before is None or before.mode != "customer_only" or after.mode == "customer_only":
        return
    # Embedding admission takes this lock, so no embedding with the tenant's
    # own model can land between this check and the caller's save.
    lock_scope(session, tenant_id, AI_COST)
    if embedding_model_locked(session, tenant_id):
        raise CreditGrantError(
            "This organization already embedded documents with its own model. "
            "Lodge-funded AI would move it to Lodge's embedding model and break "
            "search over them."
        )


def _deployment_embedding_route(session: Session) -> IncludedAIModel:
    """The embedding model a funded tenant uses, which credits must also cover."""
    try:
        embedder = deployment_embedding_config(session)
    except RuntimeError as exc:
        raise CreditGrantError(
            "Lodge has no embedding model connected, so credits cannot cover search. "
            "Connect one in AI settings."
        ) from exc
    row = find_by_provider_and_id(session, embedder.provider, embedder.model)
    if row is None or row.input_price_per_1m is None:
        raise CreditGrantError(
            "Lodge's embedding model has no price, so credits cannot cover it. "
            "Set its price in AI settings."
        )
    return IncludedAIModel(provider=row.provider, model=row.model_id)


def build_credit_policy(
    session: Session,
    tenant_id: uuid.UUID,
    *,
    provider: str,
    model: str,
    monthly_usd: float,
    current: AIFundingPolicy | None,
) -> AIFundingPolicy:
    """The funding policy for a grant of ``monthly_usd`` a month on ``provider/model``.

    The caller has refreshed settings (``funding_policy`` does), so Lodge's
    provider keys read below are current.
    """
    if not 0 < monthly_usd <= MAX_MONTHLY_CREDIT_USD:
        raise CreditGrantError(
            f"Monthly credits must be more than $0 and at most ${MAX_MONTHLY_CREDIT_USD:,.0f}."
        )
    chat = IncludedAIModel(provider=provider, model=model)
    policy = AIFundingPolicy(
        mode="funded",
        included_monthly_usd=monthly_usd,
        included_models=[chat],
        after_allowance="pause",
        agent_model=chat,
    )
    check_funding_change(session, tenant_id, before=current, after=policy)
    update: dict[str, object] = {"included_models": [chat, _deployment_embedding_route(session)]}
    if current is not None:
        update["request_reservation_usd"] = current.request_reservation_usd
    return policy.model_copy(update=update)


def credit_models(rows: Iterable[LLMModel]) -> list[dict[str, object]]:
    """The models an admin can grant credits on right now, by provider, cheapest first."""
    eligible = sorted(
        (row for row in rows if _credit_model_problem(row) is None),
        key=lambda row: (row.provider, row.output_price_per_1m or 0, row.model_id),
    )
    return [
        {
            "provider": row.provider,
            "provider_name": PROVIDERS[row.provider].display_name,
            "model": row.model_id,
            "name": row.display_name,
            "input_price_per_1m": row.input_price_per_1m,
            "output_price_per_1m": row.output_price_per_1m,
        }
        for row in eligible
    ]


def revoked_credit_policy() -> AIFundingPolicy:
    """No Lodge-paid AI: the tenant runs on its own provider keys."""
    return CUSTOMER_ONLY_AI.model_copy(deep=True)


__all__ = [
    "CreditGrantError",
    "build_credit_policy",
    "check_funding_change",
    "credit_models",
    "revoked_credit_policy",
]
