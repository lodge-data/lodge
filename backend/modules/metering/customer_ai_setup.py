"""Connect a tenant's own AI: choose models, test keys, save the choice.

The chat/agent model and the embedding model are stored as tenant overrides
(``agent_model`` and ``openai_embedding_model``, both ``provider:model``) and
the provider key and endpoint as the encrypted ``provider_*`` overrides, the
same rows credential resolution reads. Every key is tested with a live call
before it is saved.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

import httpx
from sqlmodel import Session, col, select

from backend.core.io.http_body import BodyTooLargeError, BoundedBodyTransport
from backend.core.llm.providers import (
    PROVIDERS,
    customer_endpoint_problem,
    normalize_openai_compat_api_base,
    provider_models_auth_headers,
)
from backend.core.llm.registry_store import find_by_provider_and_id
from backend.core.settings.tenant_store import get_tenant_override, set_tenant_override
from backend.models.pipelines.llm_models import LLMModel
from backend.models.usage.admissions import UsageAdmission
from backend.modules.analytics import events as analytics_events
from backend.modules.metering.admission import lock_scope
from backend.modules.metering.ai_funding import AI_COST
from backend.modules.metering.customer_ai import (
    CUSTOMER_EMBEDDING_DIMENSIONS,
    CUSTOMER_EMBEDDING_MODELS,
    clear_customer_only_cache,
    customer_embedding_model,
    is_customer_only,
    tenant_model_reference,
)

# Providers a customer can bring a key for. The Codex login is Lodge's own.
CUSTOMER_PROVIDERS = (
    "openai",
    "anthropic",
    "azure_openai",
    "google_ai_studio",
    "xai",
    "mistral",
    "deepseek",
    "openrouter",
    "minimax",
    "custom",
)
if not set(CUSTOMER_PROVIDERS) <= set(PROVIDERS):
    raise RuntimeError("Every customer provider needs a provider spec.")
LOCKED_EMBEDDING_MESSAGE = (
    "This organization already has search vectors from its current embedding "
    "model, so the model cannot change. You can still replace the key."
)
_TEST_TIMEOUT_SECONDS = 15.0
_TEST_TEXT = "Lodge connection test"
# The probe reads a models list or one test embedding. 4 MiB holds a models
# list of thousands of entries (OpenRouter lists a few hundred) and a
# 1536-dimension float vector many times over, while stopping a compressed
# bomb from a hostile endpoint before it decodes into gigabytes.
_TEST_RESPONSE_MAX_BYTES = 4 * 1024 * 1024


class AISetupError(ValueError):
    """The submitted provider, model, key or endpoint cannot be used."""


@dataclass(frozen=True)
class SetupChoice:
    provider: str
    model: str
    api_key: str | None
    api_base: str | None


def setup_status(session: Session, tenant_id: uuid.UUID) -> dict[str, object]:
    agent = tenant_model_reference(session, tenant_id, "agent_model")
    embedding = tenant_model_reference(session, tenant_id, "openai_embedding_model")
    enabled_embeddings = _enabled_embedding_routes(session)
    saved = _providers_with_keys(session, tenant_id)
    customer_only = is_customer_only(session, tenant_id)
    return {
        "customer_only": customer_only,
        # Whether the AI Lodge provides actually resolves for this tenant. A
        # customer-only tenant never uses Lodge AI, so it is always False there.
        "lodge_ai_ready": not customer_only and _lodge_ai_ready(session),
        "agent": _route_status(agent, saved),
        "embedding": {
            **_route_status(embedding, saved),
            "locked": embedding_model_locked(session, tenant_id),
        },
        "providers": [
            {
                "provider": name,
                "label": PROVIDERS[name].display_name,
                "key_saved": name in saved,
            }
            for name in CUSTOMER_PROVIDERS
        ],
        "agent_models": [
            {"provider": row.provider, "model": row.model_id, "vision": row.supports_vision}
            for row in _agent_models(session)
        ],
        "embedding_models": [
            {"provider": item.provider, "model": item.model, "label": item.label}
            for item in CUSTOMER_EMBEDDING_MODELS
            if (item.provider, item.model) in enabled_embeddings
        ],
    }


def _lodge_ai_ready(session: Session) -> bool:
    """True when both a chat model and an embedding model resolve right now.

    Runs under the request's tenant context, so the answer is this tenant's.
    """
    from backend.core.llm.dispatch import has_active_agent, has_active_embedder

    return has_active_agent(session) and has_active_embedder(session)


def save_agent(
    session: Session, tenant_id: uuid.UUID, choice: SetupChoice, *, updated_by: str
) -> None:
    row = _model_row(session, choice.provider, choice.model)
    if row is None or not row.supports_tools:
        raise AISetupError("Choose an enabled model that supports tool use.")
    key, base = _credentials(session, tenant_id, choice)
    _test_chat(choice.provider, key, base)
    _commit_choice(session, tenant_id, choice, "agent_model", updated_by=updated_by)


def save_embedding(
    session: Session, tenant_id: uuid.UUID, choice: SetupChoice, *, updated_by: str
) -> None:
    reference = f"{choice.provider}:{choice.model}"
    if customer_embedding_model(reference) is None:
        raise AISetupError("Choose one of the supported embedding models.")
    _refuse_locked_model_change(session, tenant_id, reference)
    row = _model_row(session, choice.provider, choice.model)
    if row is None or not row.supports_embedding:
        raise AISetupError("This embedding model is not enabled on this deployment.")
    key, base = _credentials(session, tenant_id, choice)
    _test_embedding(choice.provider, choice.model, key, base)
    _commit_choice(session, tenant_id, choice, "openai_embedding_model", updated_by=updated_by)


def _commit_choice(
    session: Session,
    tenant_id: uuid.UUID,
    choice: SetupChoice,
    setting: str,
    *,
    updated_by: str,
) -> None:
    """Store the key, endpoint and model choice in one transaction.

    The live provider test runs before this, outside the lock, so a slow
    provider never holds the tenant's AI admission lock. Under the lock the
    embedding lock is checked again: admission takes the same lock, so no
    embedding call can start between the check and the commit.
    """
    reference = f"{choice.provider}:{choice.model}"
    lock_scope(session, tenant_id, AI_COST)
    if setting == "openai_embedding_model":
        _refuse_locked_model_change(session, tenant_id, reference)
    _store_credentials(session, tenant_id, choice, updated_by=updated_by)
    set_tenant_override(session, tenant_id, setting, reference, updated_by, commit=False)
    if setting == "agent_model":
        _customer_key_takes_over(session, tenant_id, choice)
    _report_connected(session, tenant_id, choice, setting, updated_by=updated_by)
    session.commit()
    clear_customer_only_cache(tenant_id)


def _customer_key_takes_over(session: Session, tenant_id: uuid.UUID, choice: SetupChoice) -> None:
    """Let the saved chat key pay once the tenant's Lodge-paid AI credit is used up.

    A credit policy pins every workload to one included model and, by
    default, pauses AI when the month's amount runs out. With its own chat
    model and key saved, the tenant continues on them instead
    (``after_allowance="customer_key"``), and admission routes those calls to
    the saved model rather than the pinned one. Only Free and the Growth
    trial switch: funding an operator set for a managed or contract
    organization stays as the operator set it, as does funding without a
    pinned credit model (customer-only, unrestricted or billed plans).
    """
    from backend.models.tenants.tenants import Tenant
    from backend.modules.metering.policy import AIFundingPolicy

    tenant = session.get(Tenant, tenant_id)
    raw = (tenant.settings_json or {}).get("ai_funding") if tenant is not None else None
    if tenant is None or raw is None:
        return
    if tenant.plan != "free" and not tenant.on_growth_trial:
        return
    policy = AIFundingPolicy.model_validate(raw)
    if policy.mode != "funded" or policy.agent_model is None:
        return
    updated = policy.model_copy(
        update={
            "after_allowance": "customer_key",
            "customer_provider": choice.provider,
            "customer_model": choice.model,
        }
    )
    tenant.settings_json = {
        **(tenant.settings_json or {}),
        "ai_funding": AIFundingPolicy.model_validate(updated.model_dump()).model_dump(mode="json"),
    }
    session.add(tenant)


def _report_connected(
    session: Session,
    tenant_id: uuid.UUID,
    choice: SetupChoice,
    setting: str,
    *,
    updated_by: str,
) -> None:
    """Report the AI this save connects; sent only once the save commits.

    ``updated_by`` is the acting user's id; anything else reports no user.
    """
    try:
        user_id: uuid.UUID | None = uuid.UUID(updated_by)
    except ValueError:
        user_id = None
    if (choice.api_key or "").strip():
        analytics_events.ai_key_connected(
            tenant_id=tenant_id, provider=choice.provider, user_id=user_id, session=session
        )
    if setting == "openai_embedding_model":
        analytics_events.embeddings_configured(
            tenant_id=tenant_id, provider=choice.provider, user_id=user_id, session=session
        )


def _refuse_locked_model_change(session: Session, tenant_id: uuid.UUID, reference: str) -> None:
    if _changes_locked_embedding_model(session, tenant_id, reference):
        raise AISetupError(LOCKED_EMBEDDING_MESSAGE)


def _changes_locked_embedding_model(session: Session, tenant_id: uuid.UUID, reference: str) -> bool:
    current = tenant_model_reference(session, tenant_id, "openai_embedding_model")
    return bool(current) and current != reference and embedding_model_locked(session, tenant_id)


def managed_override_problem(
    session: Session, tenant_id: uuid.UUID, key: str, *, value: object | None
) -> str | None:
    """Why a raw tenant-config write of ``key`` is refused, or None if allowed.

    Customer-only tenants set their models, keys and endpoints through AI
    settings, which tests every key and enforces the embedding lock. The raw
    override routes may still clear a provider key (revoking it), but may not
    set one. For every tenant, a locked embedding model cannot be changed or
    cleared there either.
    """
    if key == "openai_embedding_model" and _changes_locked_embedding_model(
        session, tenant_id, str(value or "").strip()
    ):
        return LOCKED_EMBEDDING_MESSAGE
    if not is_customer_only(session, tenant_id) or key not in _managed_keys():
        return None
    if value is None and key.startswith("provider_"):
        return None
    return "Set models, keys and endpoints for this organization in AI settings."


def _managed_keys() -> frozenset[str]:
    keys = {"agent_model", "openai_embedding_model"}
    for name in CUSTOMER_PROVIDERS:
        spec = PROVIDERS[name]
        keys.update(k for k in (spec.api_key_setting, spec.api_base_setting) if k)
    return frozenset(keys)


def embedding_model_locked(session: Session, tenant_id: uuid.UUID) -> bool:
    """True once a customer-paid embedding call has run or is still running.

    From then on stored vectors are in that model's space; switching models
    would make search compare vectors from two different models. In-flight
    (``reserved``) and unsettled (``uncertain``) calls count: a batch submitted
    before a switch still writes vectors from the old model.
    """
    purpose = UsageAdmission.details["purpose"].as_string()
    found = session.exec(
        select(UsageAdmission.id)
        .where(
            UsageAdmission.tenant_id == tenant_id,
            UsageAdmission.metric == AI_COST,
            UsageAdmission.payer == "customer",
            UsageAdmission.status != "failed",
            purpose.in_(["embedding", "embedding_batch"]),
        )
        .limit(1)
    ).first()
    return found is not None


def ai_setup_complete(session: Session, tenant_id: uuid.UUID) -> bool:
    """Both the chat model and the embedding model are connected, as ``setup_status`` reports."""
    saved = _providers_with_keys(session, tenant_id)
    return all(
        _route_status(tenant_model_reference(session, tenant_id, key), saved)["connected"]
        for key in ("agent_model", "openai_embedding_model")
    )


def _route_status(reference: str, saved: set[str]) -> dict[str, object]:
    provider, _, model = reference.partition(":")
    return {
        "provider": provider or None,
        "model": model or None,
        "connected": bool(provider and model and provider in saved),
    }


def _providers_with_keys(session: Session, tenant_id: uuid.UUID) -> set[str]:
    """Customer providers whose saved key decrypts, the same test runtime applies."""
    return {
        name
        for name in CUSTOMER_PROVIDERS
        if get_tenant_override(session, tenant_id, PROVIDERS[name].api_key_setting)
    }


def _agent_models(session: Session) -> list[LLMModel]:
    query = select(LLMModel).where(
        col(LLMModel.enabled).is_(True),
        col(LLMModel.provider).in_(CUSTOMER_PROVIDERS),
        col(LLMModel.supports_tools).is_(True),
    )
    return list(session.exec(query.order_by(LLMModel.provider, LLMModel.model_id)).all())


def _enabled_embedding_routes(session: Session) -> set[tuple[str, str]]:
    rows = session.exec(
        select(LLMModel.provider, LLMModel.model_id).where(
            col(LLMModel.enabled).is_(True), col(LLMModel.supports_embedding).is_(True)
        )
    ).all()
    return {(provider, model_id) for provider, model_id in rows}


def _model_row(session: Session, provider: str, model: str) -> LLMModel | None:
    if provider not in CUSTOMER_PROVIDERS:
        raise AISetupError("This provider cannot be connected with a customer key.")
    row = find_by_provider_and_id(session, provider, model)
    return row if row is not None and row.enabled else None


def _credentials(session: Session, tenant_id: uuid.UUID, choice: SetupChoice) -> tuple[str, str]:
    """The key and endpoint to test: the submitted ones, else the saved ones."""
    spec = PROVIDERS[choice.provider]
    submitted_key = (choice.api_key or "").strip()
    key = submitted_key or get_tenant_override(session, tenant_id, spec.api_key_setting)
    if not key:
        raise AISetupError("Enter an API key for this provider.")
    saved_base = normalize_openai_compat_api_base(
        get_tenant_override(session, tenant_id, spec.api_base_setting) or spec.default_api_base
    )
    submitted_base = normalize_openai_compat_api_base((choice.api_base or "").strip())
    if submitted_base and submitted_base != saved_base and not submitted_key:
        # A saved key is never sent to an endpoint it was not saved with.
        raise AISetupError("Enter the API key again to change this provider's endpoint.")
    base = submitted_base or saved_base
    problem = customer_endpoint_problem(choice.provider, base)
    if problem is not None:
        raise AISetupError(f"This endpoint is not allowed: {problem}.")
    return str(key), str(base)


def _store_credentials(
    session: Session, tenant_id: uuid.UUID, choice: SetupChoice, *, updated_by: str
) -> None:
    spec = PROVIDERS[choice.provider]
    api_key = (choice.api_key or "").strip()
    api_base = (choice.api_base or "").strip()
    if api_key:
        set_tenant_override(
            session, tenant_id, spec.api_key_setting, api_key, updated_by, commit=False
        )
    if api_base:
        set_tenant_override(
            session,
            tenant_id,
            spec.api_base_setting,
            normalize_openai_compat_api_base(api_base),
            updated_by,
            commit=False,
        )


def _test_chat(provider: str, key: str, base: str) -> None:
    """List models with the key: proves the key and endpoint without spending."""
    _request("GET", f"{base.rstrip('/')}/models", provider, key, None)


def _test_embedding(provider: str, model: str, key: str, base: str) -> None:
    """Embed one short text and check the vector width the columns require."""
    if provider == "google_ai_studio":
        from backend.core.embeddings.google_ai_studio import _native_api_base

        data = _request(
            "POST",
            f"{_native_api_base(base)}/models/{model}:embedContent",
            provider,
            key,
            {
                "content": {"parts": [{"text": _TEST_TEXT}]},
                "outputDimensionality": CUSTOMER_EMBEDDING_DIMENSIONS,
            },
        )
        vector = (data.get("embedding") or {}).get("values")
    else:
        data = _request(
            "POST",
            f"{base.rstrip('/')}/embeddings",
            provider,
            key,
            {"model": model, "input": [_TEST_TEXT], "dimensions": CUSTOMER_EMBEDDING_DIMENSIONS},
        )
        vector = ((data.get("data") or [{}])[0]).get("embedding")
    if not isinstance(vector, list) or len(vector) != CUSTOMER_EMBEDDING_DIMENSIONS:
        raise AISetupError(
            f"The model did not return {CUSTOMER_EMBEDDING_DIMENSIONS}-dimension vectors."
        )


def _request(method: str, url: str, provider: str, key: str, body: dict | None) -> dict:
    # Same authentication the runtime uses: Gemini's native embedding API takes
    # x-goog-api-key; Anthropic's /models endpoint takes x-api-key + version;
    # every other OpenAI-compatible endpoint takes a bearer key.
    native_gemini = provider == "google_ai_studio" and body is not None
    if native_gemini:
        headers = {"x-goog-api-key": key}
    elif body is None:
        headers = provider_models_auth_headers(provider, key)
    else:
        headers = {"Authorization": f"Bearer {key}"}
    from lodge_egress import EgressError, GuardedTransport, require_public_peer

    try:
        # The endpoint passed the SSRF check, but a name can resolve again to
        # a private address. The guarded transport resolves it itself and
        # refuses to dial one, so the key is never sent there. The bounded
        # transport around it decodes the answer within its cap.
        with httpx.Client(
            transport=BoundedBodyTransport(_TEST_RESPONSE_MAX_BYTES, GuardedTransport()),
            timeout=_TEST_TIMEOUT_SECONDS,
            follow_redirects=False,
            trust_env=False,
            event_hooks={"response": [require_public_peer]},
        ) as client:
            response = client.request(method, url, headers=headers, json=body)
    except EgressError as exc:
        raise AISetupError("This endpoint is not allowed: it is not a public address.") from exc
    except BodyTooLargeError as exc:
        raise AISetupError(
            f"The provider returned a response larger than {_TEST_RESPONSE_MAX_BYTES} bytes."
        ) from exc
    except httpx.HTTPError as exc:
        raise AISetupError(f"Could not reach the provider: {type(exc).__name__}.") from exc
    if response.status_code in (401, 403):
        raise AISetupError("The provider rejected this API key.")
    if response.status_code >= 400:
        raise AISetupError(f"The provider answered with HTTP {response.status_code}.")
    try:
        payload = response.json()
    except ValueError as exc:
        raise AISetupError("The provider returned a response Lodge could not read.") from exc
    return payload if isinstance(payload, dict) else {}
