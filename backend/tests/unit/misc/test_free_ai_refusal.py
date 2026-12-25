"""A Free workspace out of this month's AI: the refusal every caller sees.

Admission refuses with ``free_ai_limit_reached``. The funded client turns that
into a spend refusal whose chat error event carries the code and the plain
message (so the chat card offers the workspace's own key and an upgrade), and
whose HTTP answer is the Free plan's 402.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.core.agent.loop.error_messages import (
    _agent_error_message,
    agent_error_code,
    terminal_goal_status_for_error,
)
from backend.core.jobs.failure_codes import failure_code, known_failure_code
from backend.core.llm import funded_client
from backend.core.llm.config import AgentConfig
from backend.core.ops.spend_gate import (
    FREE_AI_LIMIT_CODE,
    FREE_AI_SCOPE,
    SpendLimitExceededError,
    SpendRefusal,
)
from backend.modules.metering.admission import AdmissionRefused
from backend.modules.metering.ai_funding import FREE_AI_LIMIT_REACHED

FREE_MESSAGE = (
    "Your free workspace used this month's AI. Connect your own AI key or upgrade to keep going."
)


def _agent() -> AgentConfig:
    return AgentConfig(api_key="k", base_url=None, model="gpt-6.1-terra", provider="azure_openai")


def _free_refusal() -> SpendLimitExceededError:
    return SpendLimitExceededError(SpendRefusal(scope=FREE_AI_SCOPE, detail="free AI used"))


class _Session:
    def __enter__(self):
        return self

    def __exit__(self, *_):
        return None

    def commit(self):
        return None


def test_admission_refusal_becomes_the_free_spend_refusal(monkeypatch):
    tenant_id = uuid.uuid4()
    monkeypatch.setattr(funded_client, "get_tenant_id", lambda: tenant_id)
    monkeypatch.setattr(funded_client, "get_project_id", lambda: None)
    monkeypatch.setattr(funded_client, "get_control_session", _Session)
    monkeypatch.setattr(
        funded_client,
        "admit_ai_call",
        Mock(side_effect=AdmissionRefused("ai_cost_microusd", FREE_AI_LIMIT_REACHED)),
    )

    with pytest.raises(SpendLimitExceededError) as refused:
        funded_client.admit(_agent())

    assert refused.value.refusal.scope == FREE_AI_SCOPE
    assert refused.value.refusal.client_message == FREE_MESSAGE
    assert refused.value.error_code == FREE_AI_LIMIT_CODE == "free_ai_limit_reached"


def test_other_ai_refusals_keep_the_generic_spend_refusal(monkeypatch):
    monkeypatch.setattr(funded_client, "get_tenant_id", uuid.uuid4)
    monkeypatch.setattr(funded_client, "get_project_id", lambda: None)
    monkeypatch.setattr(funded_client, "get_control_session", _Session)
    monkeypatch.setattr(
        funded_client, "admit_ai_call", Mock(side_effect=AdmissionRefused("ai_cost_microusd"))
    )

    with pytest.raises(SpendLimitExceededError) as refused:
        funded_client.admit(_agent())

    assert refused.value.refusal.scope == "quota"
    assert refused.value.error_code is None


def test_the_chat_error_event_carries_the_free_code_and_message():
    exc = _free_refusal()

    assert _agent_error_message(exc) == FREE_MESSAGE
    assert agent_error_code(exc) == {"code": "free_ai_limit_reached", "settings_path": "/admin/ai"}
    assert terminal_goal_status_for_error(exc) == "usage_limited"


def test_the_code_survives_a_wrapping_error_and_is_a_known_failure_code():
    try:
        try:
            raise _free_refusal()
        except SpendLimitExceededError as inner:
            raise RuntimeError("step failed") from inner
    except RuntimeError as outer:
        assert failure_code(outer) == "free_ai_limit_reached"
    assert known_failure_code("free_ai_limit_reached") == "free_ai_limit_reached"
    generic = SpendLimitExceededError(SpendRefusal(scope="tenant_budget", detail="cap"))
    assert failure_code(generic) is None
    assert agent_error_code(generic) == {}


def test_the_agent_loop_streams_the_free_error(monkeypatch):
    """The runner's model-call failure path builds its error event from these helpers."""
    from backend.core.agent.loop import runner

    exc = _free_refusal()
    data = {
        "message": runner._agent_error_message(exc),
        "detail": runner.agent_error_detail(exc),
        "terminal_goal_status": runner.terminal_goal_status_for_error(exc),
        **runner.agent_error_code(exc),
    }

    assert data["code"] == "free_ai_limit_reached"
    assert data["message"] == FREE_MESSAGE
    json.dumps(data)


def test_http_routes_answer_the_free_ai_refusal_with_the_free_402():
    from backend.api.free_limits import free_ai_refusal

    response = free_ai_refusal(_free_refusal())

    assert response is not None and response.status_code == 402
    assert json.loads(response.body) == {
        "detail": {
            "code": "free_limit_reached",
            "resource": "ai",
            "message": FREE_MESSAGE,
            "billing_url": "/admin/billing-usage",
            "ai_settings_url": "/admin/ai",
        }
    }
    budget = SpendLimitExceededError(SpendRefusal(scope="tenant_budget", detail="cap"))
    assert free_ai_refusal(budget) is None


def test_http_routes_answer_a_free_storage_refusal_with_the_free_402():
    from backend.api.free_limits import register_free_storage_refusal
    from backend.modules.object_storage.quota import FreeStorageLimitReached

    app = FastAPI()
    register_free_storage_refusal(app)

    @app.post("/upload")
    def upload():
        raise FreeStorageLimitReached("full")

    response = TestClient(app).post("/upload")
    assert response.status_code == 402
    detail = response.json()["detail"]
    assert (detail["code"], detail["resource"]) == ("free_limit_reached", "storage")
    assert "ai_settings_url" not in detail


def test_funded_session_surfaces_the_refusal_before_any_model_call(monkeypatch):
    from backend.core.agent.loop import funded_session

    monkeypatch.setattr(funded_session, "admit", Mock(side_effect=_free_refusal()))
    session = funded_session.FundedModelSession(
        Mock(),
        {
            "api_key": "k",
            "base_url": None,
            "provider": "azure_openai",
            "model": "gpt-6.1-terra",
            "client_type": "openai",
            "supports_reasoning": False,
            "supports_vision": True,
        },
    )

    with pytest.raises(SpendLimitExceededError) as refused:
        asyncio.run(session.create_stream(messages=[]))
    assert refused.value.error_code == "free_ai_limit_reached"
