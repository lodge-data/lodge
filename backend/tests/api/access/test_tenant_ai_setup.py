"""Connecting a workspace's own AI over HTTP, as the setup walkthrough does.

Every key is proven with a live provider call before it is saved (mocked here
at the HTTP transport), only administrators may connect providers, and the
embedding model cannot change once vectors exist in its space.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field

import httpx
import pytest
from fastapi.testclient import TestClient
from lodge_egress import GuardedTransport
from sqlmodel import Session, select

from backend.core.auth.local import hash_password
from backend.core.auth.tokens import issue_token_pair
from backend.core.io.http_body import BoundedBodyTransport
from backend.core.settings.tenant_store import get_tenant_override
from backend.models.access.role_definitions import RoleDefinition
from backend.models.access.tenant_role_grants import TenantRoleGrant
from backend.models.access.users import User
from backend.models.pipelines.llm_models import LLMModel
from backend.models.tenants.tenants import Tenant
from backend.models.usage.admissions import UsageAdmission
from backend.modules.metering import customer_ai_setup
from backend.modules.metering.ai_funding import AI_COST
from backend.modules.metering.customer_ai import AINotConfiguredError, clear_customer_only_cache

pytestmark = [pytest.mark.integration, pytest.mark.tenant_isolation]

TENANT = uuid.UUID("aaaaaaaa-5555-4000-8000-000000000001")
CHAT_MODEL = "ai-setup-chat-test"
EMBED_SMALL = "text-embedding-3-small"
EMBED_LARGE = "text-embedding-3-large"

Handler = Callable[[httpx.Request], httpx.Response]


@pytest.fixture(autouse=True)
def customer_only_tenant(db_session: Session) -> None:
    db_session.add(
        Tenant(
            id=TENANT,
            name="Self serve",
            slug="self-serve-ai-setup",
            settings_json={"ai_funding": {"mode": "customer_only", "included_monthly_usd": 0}},
        )
    )
    for model_id, tools, embedding in (
        (CHAT_MODEL, True, False),
        (EMBED_SMALL, False, True),
        (EMBED_LARGE, False, True),
    ):
        row = db_session.exec(
            select(LLMModel).where(LLMModel.provider == "openai", LLMModel.model_id == model_id)
        ).first() or LLMModel(provider="openai", model_id=model_id, display_name=model_id)
        row.enabled = True
        row.supports_tools = tools
        row.supports_embedding = embedding
        row.input_price_per_1m = 1
        row.output_price_per_1m = 0 if embedding else 2
        db_session.add(row)
    db_session.commit()
    clear_customer_only_cache()


@dataclass
class FakeProvider:
    """Records provider calls and answers them with ``reply``."""

    reply: Handler
    seen: list[httpx.Request] = field(default_factory=list)
    # The address the provider's connection reached. Real clients report it
    # through the ``network_stream`` extension; setup refuses a private one.
    peer: str = "34.120.0.10"


class _PeerStream:
    def __init__(self, address: str) -> None:
        self._address = address

    def get_extra_info(self, name: str) -> object:
        return (self._address, 443) if name == "server_addr" else None


@pytest.fixture
def provider(monkeypatch: pytest.MonkeyPatch) -> FakeProvider:
    fake = FakeProvider(reply=_ok)
    real_client = httpx.Client

    def _handle(request: httpx.Request) -> httpx.Response:
        fake.seen.append(request)
        response = fake.reply(request)
        response.extensions["network_stream"] = _PeerStream(fake.peer)
        return response

    def _client(*, transport: httpx.BaseTransport, **kwargs: object) -> httpx.Client:
        # Setup must dial through the guarded transport, inside the bounded
        # one. The fake stands in for the network behind them.
        assert isinstance(transport, BoundedBodyTransport)
        assert isinstance(transport._transport, GuardedTransport)
        transport.close()
        return real_client(transport=httpx.MockTransport(_handle), **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(customer_ai_setup.httpx, "Client", _client)
    return fake


def _ok(request: httpx.Request) -> httpx.Response:
    if request.url.path.endswith("/models"):
        return httpx.Response(200, json={"data": []})
    dimensions = json.loads(request.content).get("dimensions", 1536)
    return httpx.Response(200, json={"data": [{"embedding": [0.0] * dimensions}]})


def _user(session: Session, *, is_admin: bool) -> User:
    user = User(
        id=uuid.uuid4(),
        email=f"{uuid.uuid4().hex[:8]}@selfserve.local",
        display_name="Self serve",
        hashed_password=hash_password("test-password-1234"),
        is_admin=is_admin,
        is_active=True,
        tenant_id=TENANT,
    )
    session.add(user)
    session.commit()
    return user


def _settings_writer(session: Session) -> User:
    user = _user(session, is_admin=False)
    role = RoleDefinition(
        tenant_id=TENANT,
        project_id=None,
        scope="tenant",
        key=f"custom_{uuid.uuid4().hex[:8]}",
        name="Settings editor",
        description="Test grant.",
        capabilities=["tenant.settings.read", "tenant.settings.write"],
        builtin=False,
        public_label="member",
        grants_project_read=False,
    )
    session.add(role)
    session.flush()
    session.add(TenantRoleGrant(tenant_id=TENANT, user_id=user.id, group_id=None, role_id=role.id))
    session.commit()
    return user


def _as(client: TestClient, user: User) -> TestClient:
    client.headers.update({"Authorization": f"Bearer {issue_token_pair(user).access_token}"})
    return client


def _connect_embedding(client: TestClient, model: str, key: str = "sk-own") -> httpx.Response:
    return client.put(
        "/api/admin/ai-setup/embedding",
        json={"provider": "openai", "model": model, "api_key": key},
    )


def test_status_lists_choices_for_a_customer_only_workspace(
    client: TestClient, db_session: Session
) -> None:
    res = _as(client, _user(db_session, is_admin=True)).get("/api/admin/ai-setup")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["customer_only"] is True
    # A customer-only workspace never runs on Lodge AI.
    assert body["lodge_ai_ready"] is False
    assert body["agent"]["connected"] is False
    assert body["embedding"] == {
        "provider": None,
        "model": None,
        "connected": False,
        "locked": False,
    }
    assert {"provider": "openai", "model": CHAT_MODEL, "vision": False} in body["agent_models"]
    assert all(item["provider"] != "chatgpt_codex" for item in body["providers"])
    offered = {(item["provider"], item["model"]) for item in body["embedding_models"]}
    assert ("openai", EMBED_SMALL) in offered
    # Listed only when this deployment has the model enabled for embeddings.
    enabled = set(
        db_session.exec(
            select(LLMModel.provider, LLMModel.model_id).where(
                LLMModel.enabled.is_(True), LLMModel.supports_embedding.is_(True)
            )
        ).all()
    )
    assert offered <= enabled


def test_admin_connects_the_agent_model_after_a_live_key_check(
    client: TestClient, db_session: Session, provider: FakeProvider
) -> None:
    res = _as(client, _user(db_session, is_admin=True)).put(
        "/api/admin/ai-setup/agent",
        json={"provider": "openai", "model": CHAT_MODEL, "api_key": "sk-own"},
    )
    assert res.status_code == 200, res.text
    assert res.json()["agent"] == {"provider": "openai", "model": CHAT_MODEL, "connected": True}
    assert [str(request.url) for request in provider.seen] == ["https://api.openai.com/v1/models"]
    assert provider.seen[0].headers["authorization"] == "Bearer sk-own"
    assert get_tenant_override(db_session, TENANT, "agent_model") == f"openai:{CHAT_MODEL}"
    assert get_tenant_override(db_session, TENANT, "provider_openai_api_key") == "sk-own"


def test_saved_key_is_not_sent_to_a_new_endpoint_without_re_entering_it(
    client: TestClient, db_session: Session, provider: FakeProvider
) -> None:
    admin = _as(client, _user(db_session, is_admin=True))
    connect = {"provider": "openai", "model": CHAT_MODEL}
    assert (
        admin.put("/api/admin/ai-setup/agent", json={**connect, "api_key": "sk-own"}).status_code
        == 200
    )
    provider.seen.clear()

    same = admin.put(
        "/api/admin/ai-setup/agent", json={**connect, "api_base": "https://api.openai.com/v1/"}
    )
    moved = admin.put(
        "/api/admin/ai-setup/agent", json={**connect, "api_base": "https://attacker.example/v1"}
    )

    assert same.status_code == 200, same.text
    assert moved.status_code == 400
    assert moved.json()["detail"] == "Enter the API key again to change this provider's endpoint."
    assert [request.url.host for request in provider.seen] == ["api.openai.com"]


def test_settings_writer_who_is_not_an_administrator_cannot_connect_a_key(
    client: TestClient, db_session: Session, provider: FakeProvider
) -> None:
    res = _as(client, _settings_writer(db_session)).put(
        "/api/admin/ai-setup/agent",
        json={"provider": "openai", "model": CHAT_MODEL, "api_key": "sk-own"},
    )
    assert res.status_code == 403, res.text
    assert provider.seen == []


def test_rejected_key_is_not_saved(
    client: TestClient, db_session: Session, provider: FakeProvider
) -> None:
    provider.reply = lambda _request: httpx.Response(401)
    res = _as(client, _user(db_session, is_admin=True)).put(
        "/api/admin/ai-setup/agent",
        json={"provider": "openai", "model": CHAT_MODEL, "api_key": "sk-wrong"},
    )
    assert res.status_code == 400
    assert res.json()["detail"] == "The provider rejected this API key."
    assert get_tenant_override(db_session, TENANT, "provider_openai_api_key") is None


def test_endpoint_that_connects_to_a_private_address_is_refused(
    client: TestClient, db_session: Session, provider: FakeProvider
) -> None:
    """A name that passed the SSRF check but dialled a private address (DNS
    rebinding) is refused, and nothing is saved."""
    provider.peer = "10.0.0.5"
    res = _as(client, _user(db_session, is_admin=True)).put(
        "/api/admin/ai-setup/agent",
        json={"provider": "openai", "model": CHAT_MODEL, "api_key": "sk-own"},
    )
    assert res.status_code == 400
    assert res.json()["detail"] == "This endpoint is not allowed: it is not a public address."
    assert get_tenant_override(db_session, TENANT, "provider_openai_api_key") is None


@pytest.mark.parametrize(
    "api_base",
    ["http://api.openai.com/v1", "https://169.254.169.254/v1", "https://localhost/v1"],
)
def test_unsafe_endpoints_are_refused_before_any_call(
    client: TestClient, db_session: Session, provider: FakeProvider, api_base: str
) -> None:
    res = _as(client, _user(db_session, is_admin=True)).put(
        "/api/admin/ai-setup/agent",
        json={
            "provider": "custom",
            "model": CHAT_MODEL,
            "api_key": "sk-own",
            "api_base": api_base,
        },
    )
    assert res.status_code == 400
    assert provider.seen == []


def test_tool_less_models_cannot_be_the_agent_model(
    client: TestClient, db_session: Session, provider: FakeProvider
) -> None:
    res = _as(client, _user(db_session, is_admin=True)).put(
        "/api/admin/ai-setup/agent",
        json={"provider": "openai", "model": EMBED_SMALL, "api_key": "sk-own"},
    )
    assert res.status_code == 400
    assert provider.seen == []


def test_embedding_model_must_return_the_stored_vector_width(
    client: TestClient, db_session: Session, provider: FakeProvider
) -> None:
    provider.reply = lambda _request: httpx.Response(
        200, json={"data": [{"embedding": [0.0] * 768}]}
    )
    res = _connect_embedding(_as(client, _user(db_session, is_admin=True)), EMBED_SMALL)
    assert res.status_code == 400
    assert "1536-dimension" in res.json()["detail"]
    assert get_tenant_override(db_session, TENANT, "openai_embedding_model") is None


def test_unsupported_embedding_model_is_refused(
    client: TestClient, db_session: Session, provider: FakeProvider
) -> None:
    admin = _as(client, _user(db_session, is_admin=True))
    res = _connect_embedding(admin, "text-embedding-ada-002")
    assert res.status_code == 400
    assert provider.seen == []


@pytest.mark.parametrize("admission_status", ["completed", "reserved", "uncertain"])
def test_embedding_model_locks_once_vectors_exist_but_the_key_can_rotate(
    client: TestClient,
    db_session: Session,
    provider: FakeProvider,
    admission_status: str,
) -> None:
    admin = _as(client, _user(db_session, is_admin=True))
    assert _connect_embedding(admin, EMBED_SMALL).status_code == 200
    db_session.add(
        UsageAdmission(
            tenant_id=TENANT,
            operation_id=uuid.uuid4(),
            metric=AI_COST,
            reserved=1,
            status=admission_status,
            payer="customer",
            details={"purpose": "embedding", "provider": "openai", "model": EMBED_SMALL},
        )
    )
    db_session.commit()

    switched = _connect_embedding(admin, EMBED_LARGE)
    rotated = _connect_embedding(admin, EMBED_SMALL, key="sk-rotated")

    assert switched.status_code == 400
    assert "cannot change" in switched.json()["detail"]
    assert rotated.status_code == 200, rotated.text
    assert rotated.json()["embedding"]["locked"] is True
    assert get_tenant_override(db_session, TENANT, "provider_openai_api_key") == "sk-rotated"


def test_failed_embedding_calls_do_not_lock_the_model(
    client: TestClient, db_session: Session, provider: FakeProvider
) -> None:
    admin = _as(client, _user(db_session, is_admin=True))
    assert _connect_embedding(admin, EMBED_SMALL).status_code == 200
    db_session.add(
        UsageAdmission(
            tenant_id=TENANT,
            operation_id=uuid.uuid4(),
            metric=AI_COST,
            reserved=1,
            status="failed",
            payer="customer",
            details={"purpose": "embedding"},
        )
    )
    db_session.commit()
    assert _connect_embedding(admin, EMBED_LARGE).status_code == 200


def test_unconnected_ai_answers_409_with_a_settings_link(client: TestClient) -> None:
    @client.app.get("/api/test-ai-not-configured")
    def _raise() -> None:
        raise AINotConfiguredError("embedding", "Connect your own embedding provider.")

    res = client.get("/api/test-ai-not-configured")
    assert res.status_code == 409
    assert res.json() == {
        "detail": {
            "code": "ai_not_configured",
            "message": "Connect your own embedding provider.",
            "capability": "embedding",
            "settings_path": "/admin/ai",
        }
    }


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("agent_model", f"openai:{CHAT_MODEL}"),
        ("openai_embedding_model", f"openai:{EMBED_SMALL}"),
        ("provider_openai_api_key", "sk-untested"),
        ("provider_openai_api_base", "https://attacker.example/v1"),
    ],
)
def test_raw_config_route_cannot_set_ai_settings_for_a_customer_only_workspace(
    client: TestClient, db_session: Session, key: str, value: str
) -> None:
    res = _as(client, _user(db_session, is_admin=True)).put(
        f"/api/admin/tenant-config/{key}", json={"value": value}
    )

    assert res.status_code == 409, res.text
    assert "AI settings" in res.json()["detail"]
    assert get_tenant_override(db_session, TENANT, key) is None


def test_raw_config_route_can_still_revoke_a_provider_key(
    client: TestClient, db_session: Session, provider: FakeProvider
) -> None:
    admin = _as(client, _user(db_session, is_admin=True))
    assert _connect_embedding(admin, EMBED_SMALL).status_code == 200

    res = admin.delete("/api/admin/tenant-config/provider_openai_api_key")

    assert res.status_code == 200, res.text
    assert get_tenant_override(db_session, TENANT, "provider_openai_api_key") is None


def test_raw_config_route_cannot_clear_a_locked_embedding_model(
    client: TestClient, db_session: Session, provider: FakeProvider
) -> None:
    admin = _as(client, _user(db_session, is_admin=True))
    assert _connect_embedding(admin, EMBED_SMALL).status_code == 200
    db_session.add(
        UsageAdmission(
            tenant_id=TENANT,
            operation_id=uuid.uuid4(),
            metric=AI_COST,
            reserved=1,
            status="completed",
            payer="customer",
            details={"purpose": "embedding"},
        )
    )
    db_session.commit()

    res = admin.delete("/api/admin/tenant-config/openai_embedding_model")

    assert res.status_code == 409, res.text
    assert "cannot change" in res.json()["detail"]
    assert get_tenant_override(db_session, TENANT, "openai_embedding_model") == (
        f"openai:{EMBED_SMALL}"
    )


def test_connecting_ai_reports_the_key_and_embedding_choice_to_analytics(
    client: TestClient, db_session: Session, provider: FakeProvider, recorded_analytics
) -> None:
    admin_user = _user(db_session, is_admin=True)
    admin = _as(client, admin_user)

    agent = admin.put(
        "/api/admin/ai-setup/agent",
        json={"provider": "openai", "model": CHAT_MODEL, "api_key": "sk-own"},
    )
    assert agent.status_code == 200
    assert _connect_embedding(admin, EMBED_SMALL).status_code == 200

    connected = recorded_analytics.named("ai_key_connected")
    assert [event["properties"]["provider"] for event in connected] == ["openai", "openai"]
    (embedding,) = recorded_analytics.named("embeddings_configured")
    assert embedding["properties"]["provider"] == "openai"
    assert embedding["properties"]["tenant_id"] == str(TENANT)
    assert embedding["distinct_id"] == str(admin_user.id)
    assert "sk-own" not in repr(list(recorded_analytics))


def test_a_rejected_key_reports_nothing_to_analytics(
    client: TestClient, db_session: Session, provider: FakeProvider, recorded_analytics
) -> None:
    provider.reply = lambda _request: httpx.Response(401, json={})
    admin = _as(client, _user(db_session, is_admin=True))

    assert _connect_embedding(admin, EMBED_SMALL).status_code == 400

    assert recorded_analytics.named("ai_key_connected") == []
    assert recorded_analytics.named("embeddings_configured") == []


def test_lodge_ai_ready_needs_both_a_chat_and_a_search_model(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.core.llm import dispatch

    monkeypatch.setattr(dispatch, "get_active_agent", lambda *_a, **_k: object())
    monkeypatch.setattr(dispatch, "get_active_embedder", lambda *_a, **_k: object())
    assert customer_ai_setup._lodge_ai_ready(db_session) is True

    def _missing(*_a: object, **_k: object) -> None:
        raise dispatch.EmbeddingModelMissingError()

    monkeypatch.setattr(dispatch, "get_active_embedder", _missing)
    assert customer_ai_setup._lodge_ai_ready(db_session) is False
