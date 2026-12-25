"""Codex credentials require an authenticated system administrator in any tenant scope."""

import json
import uuid

import pytest

from backend.core.llm.chatgpt_codex import (
    chatgpt_codex_auth_available,
    chatgpt_codex_headers,
    load_chatgpt_codex_auth,
    make_chatgpt_codex_async_client,
    make_chatgpt_codex_sync_client,
)
from backend.core.llm.providers import provider_configured, provider_credentials
from backend.core.middleware.principal_context import (
    AccessPrincipal,
    get_access_principal,
    principal_scope,
    set_request_principal,
)
from backend.core.middleware.tenant_context import tenant_scope


@pytest.fixture
def auth_file(tmp_path, monkeypatch):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    (tmp_path / "auth.json").write_text(
        json.dumps(
            {
                "auth_mode": "chatgpt",
                "tokens": {
                    "access_token": "test-access",
                    "refresh_token": "test-refresh",
                    "account_id": "test-account",
                },
            }
        )
    )


@pytest.mark.parametrize(
    "principal,tenant",
    [
        (None, None),
        (AccessPrincipal("user", "ordinary"), None),
        (AccessPrincipal("user", "tenant-admin"), uuid.uuid4()),
        (AccessPrincipal("service_account", "service", True), None),
        (AccessPrincipal("service_account", "service", True), uuid.uuid4()),
        (AccessPrincipal("public_app", "app", True), uuid.uuid4()),
    ],
)
def test_denied_context_cannot_read_credentials_or_send(principal, tenant, auth_file):
    with principal_scope(principal), tenant_scope(tenant):
        assert not chatgpt_codex_auth_available()
        assert not provider_configured("chatgpt_codex")
        assert provider_credentials("chatgpt_codex")[0] is None
        for read in (load_chatgpt_codex_auth, chatgpt_codex_headers):
            with pytest.raises(PermissionError, match="system administrators"):
                read()
        with pytest.raises(PermissionError, match="system administrators"):
            make_chatgpt_codex_sync_client().chat.completions.create(model="test", messages=[])


@pytest.mark.asyncio
async def test_async_customer_call_is_blocked(auth_file):
    with principal_scope(None), tenant_scope(uuid.uuid4()):
        with pytest.raises(PermissionError, match="system administrators"):
            await make_chatgpt_codex_async_client().chat.completions.create(
                model="test", messages=[]
            )


@pytest.mark.parametrize("tenant", [None, uuid.uuid4()])
def test_operator_can_read_credentials_and_context_does_not_leak(auth_file, tenant):
    with tenant_scope(tenant), principal_scope(AccessPrincipal("user", "operator", True)):
        assert chatgpt_codex_auth_available()
        assert provider_configured("chatgpt_codex")
        assert provider_credentials("chatgpt_codex")[0] == "codex-login"
        assert load_chatgpt_codex_auth().access_token == "test-access"
    with principal_scope(None):
        assert not chatgpt_codex_auth_available()


def test_later_stamp_cannot_elevate_authenticated_user():
    with principal_scope(None):
        set_request_principal("user", "ordinary")
        set_request_principal("user", "operator", system_admin=True)
        assert get_access_principal() == AccessPrincipal("user", "ordinary")


def test_stale_codex_transport_label_does_not_block_openai_api(monkeypatch):
    from backend.config import settings
    from backend.core.llm.registry_store import model_is_available
    from backend.models.pipelines.llm_models import LLMModel

    monkeypatch.setattr(settings, "provider_openai_api_key", "test-api-key")
    row = LLMModel(
        provider="openai", model_id="custom", display_name="Custom", client_type="chatgpt_codex"
    )
    with principal_scope(AccessPrincipal("user", "customer")), tenant_scope(None):
        assert model_is_available(row)
        from backend.core.llm.config import agent_client_type

        assert agent_client_type(row) == "responses_websocket"


@pytest.mark.asyncio
async def test_stream_checks_the_context_when_consumed(auth_file):
    with principal_scope(AccessPrincipal("user", "operator", True)), tenant_scope(None):
        stream = await make_chatgpt_codex_async_client().chat.completions.create(
            model="test", messages=[], stream=True
        )
    with principal_scope(AccessPrincipal("user", "customer")):
        with pytest.raises(PermissionError, match="system administrators"):
            await anext(stream)
