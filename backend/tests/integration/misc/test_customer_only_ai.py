"""Customer-only tenants run every AI call on their own keys or get a clear refusal.

A customer-only tenant must never reach a Lodge credential: not the platform
key, not a dedicated funding key, not an environment key, not the Codex login.
Funded tenants keep their existing behavior.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator

import pytest
from sqlmodel import Session, select

from backend.config import settings
from backend.core.llm.config import AgentConfig
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.settings.tenant_store import set_tenant_override
from backend.models.pipelines.llm_models import LLMModel
from backend.models.tenants.tenants import Tenant
from backend.modules.metering.admission import AdmissionRefused
from backend.modules.metering.ai_funding import admit_ai_call
from backend.modules.metering.customer_ai import (
    AINotConfiguredError,
    clear_customer_only_cache,
)
from backend.modules.metering.policy import AIFundingPolicy

pytestmark = pytest.mark.integration

PLATFORM_KEY = "sk-platform-must-never-be-used"
CUSTOMER_KEY = "sk-customer-own"
CHAT_MODEL = "customer-only-chat-test"


class _Shared:
    """Hand the test's savepoint session to code that opens its own session."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def __enter__(self) -> Session:
        return self._session

    def __exit__(self, *_args: object) -> None:
        return None


@pytest.fixture
def shared_sessions(db_session: Session, monkeypatch: pytest.MonkeyPatch) -> Session:
    from backend.core.db import session as db_session_module

    monkeypatch.setattr(db_session_module, "_session_factory", lambda: _Shared(db_session))
    monkeypatch.setattr(db_session_module, "_control_session_factory", lambda: _Shared(db_session))
    return db_session


@pytest.fixture(autouse=True)
def _platform_keys(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    from backend.core.llm.providers import PROVIDERS

    monkeypatch.setattr(settings, "openai_api_key", PLATFORM_KEY)
    monkeypatch.setattr(settings, PROVIDERS["openai"].api_key_setting, PLATFORM_KEY)
    clear_customer_only_cache()
    yield
    clear_customer_only_cache()


def _tenant(session: Session, *, customer_only: bool) -> Tenant:
    suffix = uuid.uuid4().hex[:8]
    funding = (
        {"mode": "customer_only", "included_monthly_usd": 0}
        if customer_only
        else {"included_monthly_usd": 5}
    )
    tenant = Tenant(
        name=f"BYO {suffix}", slug=f"byo-{suffix}", settings_json={"ai_funding": funding}
    )
    session.add(tenant)
    session.flush()
    return tenant


def _model(
    session: Session,
    provider: str,
    model_id: str,
    *,
    tools: bool = False,
    vision: bool = False,
    embedding: bool = False,
) -> LLMModel:
    row = session.exec(
        select(LLMModel).where(LLMModel.provider == provider, LLMModel.model_id == model_id)
    ).first()
    if row is None:
        row = LLMModel(provider=provider, model_id=model_id, display_name=model_id)
    row.enabled = True
    row.supports_tools = tools
    row.supports_vision = vision
    row.supports_embedding = embedding
    row.input_price_per_1m = 1
    row.output_price_per_1m = 2
    session.add(row)
    session.flush()
    return row


def _connect_chat(session: Session, tenant: Tenant) -> None:
    _model(session, "openai", CHAT_MODEL, tools=True)
    set_tenant_override(session, tenant.id, "provider_openai_api_key", CUSTOMER_KEY, "test")
    set_tenant_override(session, tenant.id, "agent_model", f"openai:{CHAT_MODEL}", "test")
    session.flush()


def _connect_embedding(session: Session, tenant: Tenant) -> None:
    _model(session, "openai", "text-embedding-3-small", embedding=True)
    set_tenant_override(session, tenant.id, "provider_openai_api_key", CUSTOMER_KEY, "test")
    set_tenant_override(
        session, tenant.id, "openai_embedding_model", "openai:text-embedding-3-small", "test"
    )
    session.flush()


def test_policy_rejects_lodge_funded_usage_in_customer_only_mode() -> None:
    with pytest.raises(ValueError, match="cannot include Lodge-funded usage"):
        AIFundingPolicy.model_validate({"mode": "customer_only", "included_monthly_usd": 1})


def test_customer_only_tenant_without_key_never_receives_platform_credentials(
    shared_sessions: Session,
) -> None:
    from backend.core.llm.providers import provider_credentials

    tenant = _tenant(shared_sessions, customer_only=True)
    with tenant_scope(tenant.id):
        key, base = provider_credentials("openai", shared_sessions)
        codex_key, _ = provider_credentials("chatgpt_codex", shared_sessions)
        sessionless_key, _ = provider_credentials("openai")
    assert key is None and base
    assert codex_key is None
    assert sessionless_key is None


def test_funded_tenant_still_receives_platform_credentials(shared_sessions: Session) -> None:
    from backend.core.llm.providers import provider_credentials

    tenant = _tenant(shared_sessions, customer_only=False)
    with tenant_scope(tenant.id):
        key, _ = provider_credentials("openai", shared_sessions)
    assert key == PLATFORM_KEY


@pytest.mark.parametrize(
    "resolve",
    [
        pytest.param(
            lambda s: __import__(
                "backend.core.llm.dispatch", fromlist=["get_active_agent"]
            ).get_active_agent(s),
            id="agent",
        ),
        pytest.param(
            lambda s: __import__(
                "backend.core.llm.dispatch", fromlist=["get_active_embedder"]
            ).get_active_embedder(s),
            id="embedder",
        ),
    ],
)
def test_unconfigured_customer_only_tenant_gets_ai_not_configured(
    shared_sessions: Session, resolve
) -> None:
    tenant = _tenant(shared_sessions, customer_only=True)
    with tenant_scope(tenant.id), pytest.raises(AINotConfiguredError) as raised:
        resolve(shared_sessions)
    assert raised.value.code == "ai_not_configured"


def test_platform_key_fallback_refuses_customer_only_tenant(shared_sessions: Session) -> None:
    from backend.core.embeddings.openai import OpenAIEmbeddingProvider

    tenant = _tenant(shared_sessions, customer_only=True)
    with tenant_scope(tenant.id), pytest.raises(AINotConfiguredError):
        OpenAIEmbeddingProvider()


def test_web_search_and_entity_embedder_refuse_lodge_keys(shared_sessions: Session) -> None:
    from backend.core.agent.web_search_tool import pipeline_exa_api_key
    from backend.modules.ontology.identity_resolution.candidates import entity_embedder

    tenant = _tenant(shared_sessions, customer_only=True)
    with tenant_scope(tenant.id):
        with pytest.raises(AINotConfiguredError):
            pipeline_exa_api_key("exa-platform")
        with pytest.raises(AINotConfiguredError):
            entity_embedder.refuse_platform_ai("embedding")


def test_connected_customer_only_tenant_runs_on_its_own_key(shared_sessions: Session) -> None:
    from backend.core.llm.dispatch import get_active_agent, get_active_embedder

    tenant = _tenant(shared_sessions, customer_only=True)
    _connect_chat(shared_sessions, tenant)
    _connect_embedding(shared_sessions, tenant)
    with tenant_scope(tenant.id):
        agent = get_active_agent(shared_sessions)
        embedder = get_active_embedder(shared_sessions)
    assert (agent.provider, agent.model, agent.api_key) == ("openai", CHAT_MODEL, CUSTOMER_KEY)
    assert (embedder.model, embedder.api_key, embedder.dimensions) == (
        "text-embedding-3-small",
        CUSTOMER_KEY,
        1536,
    )


def test_admission_routes_chat_to_the_tenants_model_and_key(shared_sessions: Session) -> None:
    tenant = _tenant(shared_sessions, customer_only=True)
    _connect_chat(shared_sessions, tenant)
    platform_default = AgentConfig(
        api_key=PLATFORM_KEY, base_url=None, provider="openai", model="gpt-platform-default"
    )
    with tenant_scope(tenant.id):
        call = admit_ai_call(
            shared_sessions, tenant_id=tenant.id, project_id=None, agent=platform_default
        )
    assert call.payer == "customer"
    assert (call.agent.model, call.agent.api_key) == (CHAT_MODEL, CUSTOMER_KEY)


def test_admission_without_a_chosen_model_is_ai_not_configured(shared_sessions: Session) -> None:
    tenant = _tenant(shared_sessions, customer_only=True)
    agent = AgentConfig(api_key=PLATFORM_KEY, base_url=None, provider="openai", model="any")
    with tenant_scope(tenant.id), pytest.raises(AdmissionRefused, match="ai_not_configured"):
        admit_ai_call(shared_sessions, tenant_id=tenant.id, project_id=None, agent=agent)


def test_funded_client_turns_refusal_into_ai_not_configured(shared_sessions: Session) -> None:
    from backend.core.llm.funded_client import admit

    tenant = _tenant(shared_sessions, customer_only=True)
    agent = AgentConfig(api_key=PLATFORM_KEY, base_url=None, provider="openai", model="any")
    with tenant_scope(tenant.id), pytest.raises(AINotConfiguredError):
        admit(agent)


def test_customer_endpoint_must_pass_the_ssrf_check(shared_sessions: Session) -> None:
    from backend.core.llm.providers import provider_credentials

    tenant = _tenant(shared_sessions, customer_only=True)
    set_tenant_override(shared_sessions, tenant.id, "provider_custom_api_key", "k", "test")
    set_tenant_override(
        shared_sessions, tenant.id, "provider_custom_api_base", "http://169.254.169.254/v1", "test"
    )
    shared_sessions.flush()
    with tenant_scope(tenant.id), pytest.raises(AINotConfiguredError):
        provider_credentials("custom", shared_sessions)


@pytest.mark.asyncio
async def test_shared_embedder_routes_each_tenant_to_its_own_embedder(
    shared_sessions: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.core.embeddings import factory
    from backend.core.embeddings.tenant_routing import TenantRoutingEmbedder

    built: list[str] = []

    class _Recorder:
        def __init__(self, label: str) -> None:
            self.label = label

        async def embed_texts(self, texts: list[str]) -> list[list[float]]:
            return [[float(len(self.label))] for _ in texts]

        def dimension(self) -> int:
            return 1536

    def _build(config):
        built.append(config.api_key)
        return _Recorder(config.api_key)

    monkeypatch.setattr(factory, "build_embedding_provider", _build)
    funded = _tenant(shared_sessions, customer_only=False)
    byo = _tenant(shared_sessions, customer_only=True)
    _connect_embedding(shared_sessions, byo)
    platform = _Recorder("platform")
    router = TenantRoutingEmbedder(lambda: platform)

    with tenant_scope(funded.id):
        funded_vectors = await router.embed_texts(["a"])
    with tenant_scope(byo.id):
        byo_vectors = await router.embed_texts(["a"])
        await router.embed_texts(["b"])

    assert funded_vectors == [[float(len("platform"))]]
    assert byo_vectors == [[float(len(CUSTOMER_KEY))]]
    assert built == [CUSTOMER_KEY]


@pytest.mark.asyncio
async def test_shared_embedder_refuses_unconfigured_customer_only_tenant(
    shared_sessions: Session,
) -> None:
    from backend.core.embeddings.tenant_routing import TenantRoutingEmbedder

    class _Platform:
        async def embed_texts(self, texts: list[str]) -> list[list[float]]:
            raise AssertionError("platform embedder used for a customer-only tenant")

    tenant = _tenant(shared_sessions, customer_only=True)
    router = TenantRoutingEmbedder(_Platform)  # type: ignore[arg-type]
    with tenant_scope(tenant.id), pytest.raises(AINotConfiguredError):
        await router.embed_texts(["a"])


@pytest.mark.asyncio
async def test_shared_embedder_drops_cached_route_when_ai_settings_change(
    shared_sessions: Session,
) -> None:
    from backend.core.embeddings.tenant_routing import TenantRoutingEmbedder

    class _Platform:
        async def embed_texts(self, texts: list[str]) -> list[list[float]]:
            return [[0.0] for _ in texts]

    tenant = _tenant(shared_sessions, customer_only=False)
    router = TenantRoutingEmbedder(_Platform)  # type: ignore[arg-type]
    with tenant_scope(tenant.id):
        assert await router.embed_texts(["a"]) == [[0.0]]

    tenant.settings_json = {"ai_funding": {"mode": "customer_only", "included_monthly_usd": 0}}
    shared_sessions.add(tenant)
    shared_sessions.flush()
    clear_customer_only_cache(tenant.id)

    with tenant_scope(tenant.id), pytest.raises(AINotConfiguredError):
        await router.embed_texts(["a"])


@pytest.mark.asyncio
async def test_web_extraction_on_lodges_crawler_refuses_customer_only_tenant(
    shared_sessions: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace

    _fake_dns(monkeypatch, {"crawler.customer.example": "34.120.0.99"})

    from backend.core.connectors.sources.firecrawl.config import FIRECRAWL_DEFAULT_BASE_URL
    from backend.core.connectors.sources.firecrawl.structured_extraction import (
        refuse_platform_extraction,
    )

    lodge_crawler = SimpleNamespace(_base_url=FIRECRAWL_DEFAULT_BASE_URL)
    own_crawler = SimpleNamespace(_base_url="https://crawler.customer.example")
    byo = _tenant(shared_sessions, customer_only=True)
    funded = _tenant(shared_sessions, customer_only=False)

    with tenant_scope(byo.id):
        await refuse_platform_extraction(own_crawler)
        with pytest.raises(AINotConfiguredError):
            await refuse_platform_extraction(lodge_crawler)
    with tenant_scope(funded.id):
        await refuse_platform_extraction(lodge_crawler)


@pytest.mark.asyncio
async def test_search_answers_run_on_the_tenants_model_through_the_metered_client(
    shared_sessions: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace

    from backend.api import search
    from backend.core.llm import client as llm_client

    used: list[tuple[AgentConfig, bool]] = []

    class _Client:
        def __init__(self) -> None:
            self.chat = SimpleNamespace(completions=self)
            self.closed = False

        async def create(self, **kwargs):
            message = SimpleNamespace(content="grounded answer")
            return SimpleNamespace(
                choices=[SimpleNamespace(message=message)],
                model=kwargs["model"],
                usage=SimpleNamespace(total_tokens=7),
            )

        async def close(self) -> None:
            self.closed = True

    def _make(agent, *, funded: bool = True, timeout=None):
        used.append((agent, funded))
        return _Client()

    monkeypatch.setattr(llm_client, "make_async_chat_client", _make)
    tenant = _tenant(shared_sessions, customer_only=True)
    _connect_chat(shared_sessions, tenant)

    from backend.api.deps import get_session

    with tenant_scope(tenant.id):
        with get_session() as session:
            agent_config = search._answer_agent(session)
        answer = await search._answer(agent_config, [{"role": "user", "content": "q"}])

    assert answer == ("grounded answer", CHAT_MODEL, 7)
    [(agent, funded)] = used
    assert (agent.model, agent.api_key, funded) == (CHAT_MODEL, CUSTOMER_KEY, True)


def test_search_answers_refuse_an_unconfigured_customer_only_tenant(
    shared_sessions: Session,
) -> None:
    """Refused before retrieval, so no embedding call or vector search runs."""
    from backend.api import search
    from backend.api.deps import get_session

    tenant = _tenant(shared_sessions, customer_only=True)
    with tenant_scope(tenant.id), get_session() as session, pytest.raises(AINotConfiguredError):
        search._answer_agent(session)


def test_undecryptable_customer_key_never_falls_back_to_the_platform_key(
    shared_sessions: Session,
) -> None:
    from backend.core.llm.providers import provider_credentials
    from backend.models.tenants.tenant_config_overrides import TenantConfigOverride

    tenant = _tenant(shared_sessions, customer_only=True)
    shared_sessions.add(
        TenantConfigOverride(
            tenant_id=tenant.id,
            key="provider_openai_api_key",
            value="not-a-valid-ciphertext",
            is_secret=True,
            updated_by="test",
        )
    )
    shared_sessions.flush()

    with tenant_scope(tenant.id):
        key, _base = provider_credentials("openai", shared_sessions)

    assert key is None


def test_embedding_admission_refuses_a_model_the_tenant_has_since_changed(
    shared_sessions: Session,
) -> None:
    tenant = _tenant(shared_sessions, customer_only=True)
    _connect_embedding(shared_sessions, tenant)
    _model(shared_sessions, "openai", "text-embedding-3-large", embedding=True)
    resolved_before_change = AgentConfig(
        api_key=CUSTOMER_KEY,
        base_url=None,
        provider="openai",
        model="text-embedding-3-large",
    )

    with tenant_scope(tenant.id), pytest.raises(AdmissionRefused, match="embedding_model_changed"):
        admit_ai_call(
            shared_sessions,
            tenant_id=tenant.id,
            project_id=None,
            agent=resolved_before_change,
            purpose="embedding",
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "spelling",
    ["https://CRAWL.lodge.example", "https://crawl.lodge.example.", "https://crawl-alias.example"],
)
async def test_web_extraction_refuses_any_spelling_of_lodges_crawler(
    shared_sessions: Session, monkeypatch: pytest.MonkeyPatch, spelling: str
) -> None:
    from types import SimpleNamespace

    from backend.core.connectors.sources.firecrawl import structured_extraction

    _fake_dns(
        monkeypatch,
        {
            "crawl.lodge.example": "34.120.0.10",
            "crawl-alias.example": "34.120.0.10",
            "crawler.customer.example": "34.120.0.99",
        },
    )
    monkeypatch.setattr(
        structured_extraction, "FIRECRAWL_DEFAULT_BASE_URL", "https://crawl.lodge.example"
    )
    tenant = _tenant(shared_sessions, customer_only=True)

    with tenant_scope(tenant.id):
        await structured_extraction.refuse_platform_extraction(
            SimpleNamespace(_base_url="https://crawler.customer.example")
        )
        with pytest.raises(AINotConfiguredError, match="Lodge's own crawler"):
            await structured_extraction.refuse_platform_extraction(
                SimpleNamespace(_base_url=spelling)
            )


def _fake_dns(monkeypatch: pytest.MonkeyPatch, addresses: dict[str, str]) -> None:
    """Resolve the listed hosts to fixed public addresses, and nothing else."""
    import socket

    from lodge_egress import _guard

    # The SSRF guard memoises verdicts per host; start each test from DNS.
    monkeypatch.setattr(_guard, "_RESOLUTION_CACHE", {})

    def _resolve(host: str, port: object, *args: object, **kwargs: object) -> list:
        ip = addresses.get(host.rstrip(".").lower())
        if ip is None:
            raise socket.gaierror(f"no test address for {host}")
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))]

    monkeypatch.setattr(socket, "getaddrinfo", _resolve)
