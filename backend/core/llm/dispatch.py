"""Resolve the active LLM client + model from the registry.

Call sites use these helpers instead of reading settings.agent_api_key,
settings.agent_api_base, or settings.agent_model directly. The helpers
resolve credentials from the model's provider via the registry and keep
the legacy slots as read-only fallbacks for deployments that have not
selected a registry model.

Two public APIs:
- get_active_agent() -> AgentConfig with api_key, base_url, model
- get_active_embedder() -> EmbeddingConfig with api_key, base_url, model, dimensions
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from sqlmodel import Session, select

from backend.config import settings
from backend.core.llm.config import (
    AgentConfig,
    EmbeddingConfig,
    agent_client_type,
    resolve_agent_context_window,
    resolve_max_output_tokens,
)
from backend.core.llm.providers import provider_credentials
from backend.core.llm.registry import (
    model_is_available,
    resolve_credentials_for_model_id,
)
from backend.models.pipelines.llm_models import LLMModel
from backend.modules.metering.customer_ai import AINotConfiguredError

if TYPE_CHECKING:
    from backend.modules.metering.ai_funding import ChatFunding


class EmbeddingModelMissingError(AINotConfiguredError):
    """No embedding model is set up at all, as opposed to a customer-only refusal.

    Ingestion tolerates this one case: it stores documents and marks them
    ``pending_embedding`` until a search model is connected.
    """

    def __init__(self) -> None:
        super().__init__(
            "embedding",
            "No search model is connected to this organization yet. "
            "Connect one in AI settings to search and index documents.",
        )


def _assert_spend_allowed(session: Session) -> None:
    """Refuse to hand out credentials when the payer is over budget.

    This is the entry gate. Resolving a client is the one step every LLM
    path must take before it can spend, so enforcing here covers callers
    that do not yet exist rather than a hand-maintained list of call
    sites that will rot. It is not sufficient on its own: callers that
    resolve once and then loop (the agent loop, which caches its
    ``AgentConfig`` for the whole run) also gate per iteration.

    Raises :class:`SpendLimitExceededError`, which is deliberately not a
    ``RuntimeError`` — the "no model configured" handlers around these
    resolvers catch ``RuntimeError`` and must not swallow a spend refusal.
    """
    from backend.core.ops.spend_gate import assert_within_spend_limits

    assert_within_spend_limits(session)


def _row_agent_config(
    session: Session, row: LLMModel, api_key: str, base_url: str | None
) -> AgentConfig:
    return AgentConfig(
        api_key=api_key,
        base_url=base_url or None,
        model=row.model_id,
        provider=row.provider,
        client_type=agent_client_type(row),
        supports_reasoning=row.supports_reasoning,
        supports_vision=row.supports_vision,
        max_output_tokens=resolve_max_output_tokens(session),
        context_window=resolve_agent_context_window(row.context_window),
    )


def _included_plan_agent(session: Session, *, require_vision: bool = False) -> AgentConfig | None:
    """Resolve the exact provider/model included by the ambient tenant plan.

    This runs before operator-selected defaults. A free tenant cannot escape
    its funded model by changing ``agent_model`` or by entering a workload that
    normally asks for the preferred Codex model.
    """
    from backend.core.llm.customer_models import customer_only_agent
    from backend.core.middleware.tenant_context import get_tenant_id
    from backend.modules.tenants.settings import get_tenant_included_agent

    customer = customer_only_agent(session, require_vision=require_vision)
    if customer is not None:
        return customer
    constraint = get_tenant_included_agent(session, get_tenant_id())
    if constraint is None:
        return None
    provider_name, model_id = constraint
    row = session.exec(
        select(LLMModel).where(
            LLMModel.provider == provider_name,
            LLMModel.model_id == model_id,
        )
    ).first()
    if row is None or not row.enabled or not row.supports_tools:
        raise RuntimeError("The model included with this workspace is unavailable.")
    if not row.supports_vision:
        raise RuntimeError("The model included with this workspace does not accept images.")
    if not model_is_available(row):
        raise RuntimeError("The model included with this workspace is unavailable.")
    api_key, base_url = provider_credentials(row.provider, session)
    if not api_key:
        raise RuntimeError("The model included with this workspace is unavailable.")
    return _row_agent_config(session, row, api_key, base_url)


def get_active_agent(session: Session, *, enforce_spend_limits: bool = True) -> AgentConfig:
    """Resolve the active agent LLM credentials.

    ``enforce_spend_limits=False`` is for configuration probes that ask
    "is a model set up?" rather than "may I spend?" — see
    :func:`has_active_agent`. Never pass it on a path that goes on to
    make the call.

    Lookup order:
    1. Resolve an explicitly configured provider/model without provider fallback.
    2. An unregistered legacy model may use the legacy API credentials.
    3. Only when no model is configured, choose an available ChatGPT Codex
       tool-capable model from the registry.

    Then, when the tenant's AI funding cannot pay for the result (or nothing
    resolved), the first chat model its Lodge credits cover takes its place, so
    no caller defaults to a model admission is bound to refuse.

    Raises AINotConfiguredError (a RuntimeError) when no usable model is set up.
    """
    if enforce_spend_limits:
        _assert_spend_allowed(session)
    try:
        configured = _configured_agent(session)
    except AINotConfiguredError:
        covered = _covered_agent(session)
        if covered is None:
            raise
        return covered
    return _fundable_agent(session, configured)


def _fundable_agent(session: Session, agent: AgentConfig) -> AgentConfig:
    """``agent``, unless the tenant cannot pay for it and a covered model can stand in."""
    from backend.core.middleware.tenant_context import get_tenant_id
    from backend.modules.metering.ai_funding import FUNDING_UNAVAILABLE, ChatFunding

    funding = ChatFunding(session, get_tenant_id())
    if funding.of(agent.provider, agent.model) != FUNDING_UNAVAILABLE:
        return agent
    return _covered_agent(session, funding) or agent


def _covered_agent(session: Session, funding: ChatFunding | None = None) -> AgentConfig | None:
    """The first chat model the tenant's Lodge credits cover and can pay for now."""
    from backend.core.middleware.tenant_context import get_tenant_id
    from backend.modules.metering.ai_funding import FUNDING_INCLUDED, ChatFunding

    funding = funding or ChatFunding(session, get_tenant_id())
    for row in funding.covered_rows():
        if funding.of(row.provider, row.model_id) != FUNDING_INCLUDED:
            continue
        if not model_is_available(row):
            continue
        api_key, base_url = provider_credentials(row.provider, session)
        if api_key:
            return _row_agent_config(session, row, api_key, base_url)
    return None


def _configured_agent(session: Session) -> AgentConfig:
    """The plan's included model, else the configured one, else the preferred one."""
    included = _included_plan_agent(session)
    if included is not None:
        return included

    from backend.core.settings.tenant_store import resolve_setting

    model_name = (resolve_setting(session, "agent_model") or "").strip()
    if model_name:
        resolved = resolve_credentials_for_model_id(session, model_name)
        if resolved is not None:
            row, api_key, base_url = resolved
            return _row_agent_config(session, row, api_key, base_url)

    # Legacy fallback — for deployments that haven't picked a model from
    # the new dropdown yet.
    legacy_key = str(getattr(settings, "agent_api_key", "") or "").strip()
    legacy_model = (settings.agent_model or "").strip()
    if (
        legacy_key
        and legacy_model
        and legacy_model == model_name
        and ":" not in model_name
        and session.exec(select(LLMModel).where(LLMModel.model_id == legacy_model)).first() is None
    ):
        return AgentConfig(
            api_key=legacy_key,
            base_url=str(getattr(settings, "agent_api_base", "") or "").strip() or None,
            model=legacy_model,
            provider="legacy",
            max_output_tokens=resolve_max_output_tokens(session),
        )

    if model_name:
        raise AINotConfiguredError(
            "AI model",
            "The chat model chosen for this organization is unavailable. "
            "Choose an available one in AI settings.",
        )

    preferred_row = _preferred_available_agent_model(session)
    if preferred_row is not None:
        preferred_api_key, preferred_base_url = provider_credentials(
            preferred_row.provider, session
        )
        if preferred_api_key:
            return _row_agent_config(session, preferred_row, preferred_api_key, preferred_base_url)

    raise AINotConfiguredError(
        "AI model",
        "No chat model is connected to this organization yet. "
        "Connect one in AI settings to use this feature.",
    )


def get_preferred_codex_agent(
    session: Session, *, enforce_spend_limits: bool = True
) -> AgentConfig:
    """Resolve the best available Codex agent regardless of the chat default.

    Policy-bound workloads such as entity-resolution adjudication require
    Codex even when an operator selected a different model for ordinary chat.
    """
    if enforce_spend_limits:
        _assert_spend_allowed(session)

    included = _included_plan_agent(session)
    if included is not None:
        return included

    row = _preferred_available_agent_model(session)
    if row is None:
        raise RuntimeError("No available Codex agent model is configured.")
    api_key, base_url = provider_credentials(row.provider, session)
    if not api_key:
        raise RuntimeError("The configured Codex agent has no usable credentials.")
    return _row_agent_config(session, row, api_key, base_url)


def get_preferred_codex_vision_agent(
    session: Session, *, enforce_spend_limits: bool = True
) -> AgentConfig:
    """Resolve the best available Codex model that accepts image input."""
    if enforce_spend_limits:
        _assert_spend_allowed(session)

    included = _included_plan_agent(session, require_vision=True)
    if included is not None:
        return included

    row = _preferred_available_agent_model(session, require_vision=True)
    if row is None:
        raise RuntimeError("No available vision-capable Codex agent model is configured.")
    api_key, base_url = provider_credentials(row.provider, session)
    if not api_key:
        raise RuntimeError("The configured vision-capable Codex agent has no usable credentials.")
    return _row_agent_config(session, row, api_key, base_url)


def get_codex_vision_agent(
    session: Session,
    model_id: str | None = None,
    *,
    enforce_spend_limits: bool = True,
) -> AgentConfig:
    """Resolve an automatic or explicitly selected vision-capable Codex model.

    Explicit selections are strict: a disabled, unavailable, non-Codex, non-tool,
    or non-vision model fails instead of silently falling back to another model.
    """
    if enforce_spend_limits:
        _assert_spend_allowed(session)

    included = _included_plan_agent(session, require_vision=True)
    if included is not None:
        selected = (model_id or "").strip()
        if selected not in {"", "auto", included.model}:
            raise RuntimeError("This workspace is limited to its included AI model.")
        return included

    selected = (model_id or "").strip()
    if not selected or selected == "auto":
        return get_preferred_codex_vision_agent(session)
    return _selected_codex_vision_agent(session, selected)


def get_agent_for_model(
    session: Session,
    model_id: str,
    *,
    enforce_spend_limits: bool = True,
) -> AgentConfig:
    """Resolve exactly ``model_id`` on a provider that can serve it here.

    For background workloads that name their model, such as the entity-resolution
    judge. Providers are tried in order: ``openai`` (API-billed, usable by any
    worker), then any other API provider registering the same model id, then
    ``chatgpt_codex``. The last is reachable only where its own availability
    gate admits it (a signed-in system administrator), so a worker never borrows
    that login. The spend gate and a tenant's included-plan model apply first,
    as for :func:`get_preferred_codex_agent`. Raises ``RuntimeError`` when no
    provider can serve the model; it never substitutes another model.
    """
    if enforce_spend_limits:
        _assert_spend_allowed(session)

    included = _included_plan_agent(session)
    if included is not None:
        if model_id != included.model:
            raise RuntimeError(
                f"This workspace is limited to its included AI model, not {model_id!r}."
            )
        return included
    rows = session.exec(select(LLMModel).where(LLMModel.model_id == model_id)).all()
    if not rows:
        raise RuntimeError(f"Model {model_id!r} is not registered.")
    for row in sorted(rows, key=_background_provider_rank):
        if not row.enabled or not model_is_available(row):
            continue
        api_key, base_url = provider_credentials(row.provider, session)
        if api_key:
            return _row_agent_config(session, row, api_key, base_url)
    raise RuntimeError(f"Model {model_id!r} is not available on any configured provider.")


def _background_provider_rank(row: LLMModel) -> tuple[int, str]:
    if row.provider == "openai":
        return (0, row.provider)
    return (2 if row.provider == "chatgpt_codex" else 1, row.provider)


def _selected_codex_vision_agent(session: Session, selected: str) -> AgentConfig:
    label = "Codex vision model"
    row = session.exec(
        select(LLMModel).where(
            LLMModel.provider == "chatgpt_codex",
            LLMModel.model_id == selected,
        )
    ).first()
    if row is None:
        raise RuntimeError(f"Selected {label} {selected!r} is not registered.")
    if not row.enabled:
        raise RuntimeError(f"Selected {label} {selected!r} is disabled.")
    if not row.supports_tools:
        raise RuntimeError(f"Selected {label} {selected!r} does not support tools.")
    if not row.supports_vision:
        raise RuntimeError(f"Selected {label} {selected!r} does not accept images.")
    if not model_is_available(row):
        raise RuntimeError(f"Selected {label} {selected!r} is unavailable.")
    api_key, base_url = provider_credentials(row.provider, session)
    if not api_key:
        raise RuntimeError(f"Selected {label} {selected!r} has no usable credentials.")
    return _row_agent_config(session, row, api_key, base_url)


def available_codex_vision_model_ids(session: Session) -> list[str]:
    """Return deterministic connector-picker options for usable Codex vision models."""

    included = _included_plan_agent(session, require_vision=True)
    if included is not None:
        return [included.model]

    rows = session.exec(
        select(LLMModel)
        .where(LLMModel.provider == "chatgpt_codex")
        .where(LLMModel.enabled == True)  # noqa: E712
        .where(LLMModel.supports_tools == True)  # noqa: E712
        .where(LLMModel.supports_vision == True)  # noqa: E712
    ).all()
    return sorted(row.model_id for row in rows if model_is_available(row))


def has_preferred_codex_agent(session: Session) -> bool:
    try:
        get_preferred_codex_agent(session, enforce_spend_limits=False)
        return True
    except RuntimeError:
        return False


def has_active_agent(session: Session) -> bool:
    """Cheap check used by dispatch gates (e.g. before queueing extraction).

    Asks whether a model is *configured*, not whether the caller may
    spend, so it skips the spend gate: a tenant that has exhausted its
    budget still has a model set up, and answering False here would send
    callers down a "no model configured" branch that misreports why.
    The refusal belongs at the call that actually spends.
    """
    try:
        get_active_agent(session, enforce_spend_limits=False)
        return True
    except RuntimeError:
        return False


def has_active_embedder(session: Session) -> bool:
    """Whether an embedding model is set up, the embedding twin of has_active_agent."""
    try:
        get_active_embedder(session, enforce_spend_limits=False)
        return True
    except RuntimeError:
        return False


def embedder_or_none(
    session: Session, *, enforce_spend_limits: bool = True
) -> EmbeddingConfig | None:
    """The active embedder, or None when no embedding model is set up at all.

    For callers that work without search vectors (ingestion marks documents
    pending_embedding). Every other refusal, including a customer-only
    workspace that has not connected its own model, still raises.
    """
    try:
        return get_active_embedder(session, enforce_spend_limits=enforce_spend_limits)
    except EmbeddingModelMissingError:
        return None


def get_active_embedder(session: Session, *, enforce_spend_limits: bool = True) -> EmbeddingConfig:
    """Resolve the active embedding model + credentials.

    Lookup order:
    1. The embedding model named in settings.openai_embedding_model, resolved
       through the provider registry.
    2. A preferred available embedding model from the configured providers.
    3. Legacy openai_api_key + openai_embedding_model.
    """
    if enforce_spend_limits:
        _assert_spend_allowed(session)

    from backend.core.llm.customer_models import customer_embedding_config

    customer = customer_embedding_config(session)
    if customer is not None:
        return customer

    model_name = (settings.openai_embedding_model or "").strip()
    if model_name:
        named = embedder_for_model(session, model_name)
        if named is not None:
            return named

    preferred_row = _preferred_available_embedding_model(session)
    if preferred_row is not None:
        preferred_api_key, preferred_base_url = provider_credentials(
            preferred_row.provider, session
        )
        if preferred_api_key:
            return EmbeddingConfig(
                api_key=preferred_api_key,
                base_url=preferred_base_url or None,
                model=preferred_row.model_id,
                dimensions=_embedding_dimensions(preferred_row),
                provider=preferred_row.provider,
            )

    legacy_key = (settings.openai_api_key or "").strip()
    legacy_model = (settings.openai_embedding_model or "").strip()
    if legacy_key and legacy_model:
        return EmbeddingConfig(
            api_key=legacy_key,
            base_url=None,
            model=legacy_model,
            dimensions=settings.openai_embedding_dimensions,
            provider="legacy",
        )

    raise EmbeddingModelMissingError()


def embedder_for_model(session: Session, model_ref: str) -> EmbeddingConfig | None:
    """The named embedding model with its credentials, or None when unavailable.

    ``model_ref`` is a provider-qualified reference ("openai:text-embedding-3-small")
    or an unambiguous bare model id. This applies no spend gate: a caller that
    spends with it runs ``get_active_embedder`` (or the gate) first.
    """
    resolved = resolve_credentials_for_model_id(session, model_ref)
    if resolved is None:
        return None
    row, api_key, base_url = resolved
    if not row.supports_embedding:
        return None
    return EmbeddingConfig(
        api_key=api_key,
        base_url=base_url or None,
        model=row.model_id,
        dimensions=_embedding_dimensions(row),
        provider=row.provider,
    )


def _embedding_dimensions(row: LLMModel) -> int:
    if row.embedding_dimensions:
        return row.embedding_dimensions
    known = {
        ("openai", "text-embedding-3-small"): 1536,
        ("openai", "text-embedding-3-large"): 3072,
        ("google_ai_studio", "gemini-embedding-001"): 3072,
    }
    return known.get((row.provider, row.model_id), settings.openai_embedding_dimensions)


def _preferred_available_embedding_model(session: Session) -> LLMModel | None:
    rows = session.exec(
        select(LLMModel).where(LLMModel.enabled == True)  # noqa: E712
    ).all()
    embeddings = [row for row in rows if row.supports_embedding and model_is_available(row)]
    if not embeddings:
        return None

    preference = {
        ("google_ai_studio", "gemini-embedding-001"): 0,
        ("openai", "text-embedding-3-small"): 1,
        ("openai", "text-embedding-3-large"): 2,
    }
    return sorted(
        embeddings,
        key=lambda row: (
            preference.get((row.provider, row.model_id), 100),
            row.provider,
            row.model_id,
        ),
    )[0]


def _preferred_available_agent_model(
    session: Session,
    *,
    require_vision: bool = False,
) -> LLMModel | None:
    rows = session.exec(
        select(LLMModel)
        .where(LLMModel.enabled == True)  # noqa: E712
        .where(LLMModel.supports_tools == True)  # noqa: E712
        .where(LLMModel.provider == "chatgpt_codex")
    ).all()
    available = [
        row
        for row in rows
        if model_is_available(row) and (row.supports_vision or not require_vision)
    ]
    return preferred_codex_agent_row(available)


# Newest generation first. An unlisted model sorts to 100, so a whole
# generation missing from this map ranks below every older one that is
# listed: 5.6 was seeded and enabled but unreachable, and Codex-bound
# workloads -- entity-resolution adjudication among them -- silently ran on
# 5.5. Seeding a model is not enough; add each generation here or it is
# dead on arrival.
_CODEX_AGENT_PREFERENCE = {
    "gpt-5.6-luna": 0,
    "gpt-5.6-sol": 1,
    "gpt-5.6-terra": 2,
    "gpt-5.5": 3,
    "gpt-5.5-pro": 4,
    "gpt-5.4": 5,
    "gpt-5.4-pro": 6,
    "gpt-5.4-mini": 7,
    "gpt-5.4-nano": 8,
    "gpt-5.3-codex": 9,
    "gpt-5.3-codex-spark": 10,
}


def preferred_codex_agent_row(rows: list[LLMModel]) -> LLMModel | None:
    """The Codex model the platform agent defaults to among ``rows``."""
    if not rows:
        return None
    return min(rows, key=lambda row: (_CODEX_AGENT_PREFERENCE.get(row.model_id, 100), row.model_id))
