"""Funding changes credentials, never the caller's complete request or stream."""

import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from backend.core.llm import client as clients
from backend.core.llm import funded_client
from backend.core.llm.config import AgentConfig
from backend.modules.metering.ai_funding import FundedCall


@pytest.mark.asyncio
async def test_customer_stream_preserves_complete_context_and_output(monkeypatch):
    original_agent = AgentConfig(
        api_key="platform", base_url=None, model="model", provider="openai"
    )
    customer_agent = AgentConfig(
        api_key="customer", base_url=None, model="customer-model", provider="openai"
    )
    call = FundedCall(uuid.uuid4(), uuid.uuid4(), "customer", customer_agent)
    admit = Mock(return_value=call)
    settle = Mock()
    monkeypatch.setattr(funded_client, "admit", admit)
    monkeypatch.setattr(funded_client, "finish", settle)
    payload = "complete " * 2000
    usage = SimpleNamespace(
        prompt_tokens=12000,
        completion_tokens=3000,
        prompt_tokens_details=SimpleNamespace(cached_tokens=1000),
    )

    async def chunks():
        yield SimpleNamespace(text=payload[:5], usage=None)
        yield SimpleNamespace(text=payload[5:], usage=None)
        yield SimpleNamespace(text="", usage=usage)

    sdk = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=AsyncMock(return_value=chunks()))),
        close=AsyncMock(),
    )
    monkeypatch.setattr(clients, "make_async_chat_client", Mock(return_value=sdk))
    wrapper = funded_client.FundedAsyncCompletions(original_agent, Mock())
    messages = [{"role": "user", "content": "full context " * 10000}]
    stream = await wrapper.create(model="model", messages=messages, stream=True, max_tokens=50000)
    assert "".join([chunk.text async for chunk in stream]) == payload
    args = sdk.chat.completions.create.call_args.kwargs
    assert args["messages"] is messages
    assert args["max_tokens"] == 50000
    assert args["model"] == "customer-model"
    assert args["stream_options"]["include_usage"] is True
    settle.assert_called_once_with(
        call,
        {
            "prompt_tokens": 12000,
            "completion_tokens": 3000,
            "prompt_tokens_details": {"cached_tokens": 1000},
        },
        failed=False,
    )
    sdk.close.assert_awaited_once()


@pytest.mark.asyncio
async def test_refused_funding_never_calls_original_sdk(monkeypatch):
    from backend.modules.metering.admission import AdmissionRefused

    agent = AgentConfig(api_key="platform", base_url=None, model="model", provider="openai")
    original = Mock()
    monkeypatch.setattr(funded_client, "admit", Mock(side_effect=AdmissionRefused("ai_cost")))
    with pytest.raises(AdmissionRefused):
        await funded_client.FundedAsyncCompletions(agent, original).create(model="model")
    original.chat.completions.create.assert_not_called()


def test_accounting_outage_preserves_result_and_full_recovery_evidence(monkeypatch, caplog):
    from contextlib import contextmanager

    @contextmanager
    def unavailable_session():
        raise RuntimeError("database offline")
        yield

    agent = AgentConfig(api_key="do-not-log", base_url=None, model="model", provider="openai")
    call = FundedCall(uuid.uuid4(), uuid.uuid4(), "lodge", agent)
    monkeypatch.setattr(funded_client, "get_control_session", unavailable_session)
    usage = {"input_tokens": 300000, "output_tokens": 100000}
    funded_client.finish(call, usage)
    assert str(call.admission_id) in caplog.text
    assert '"output_tokens": 100000' in caplog.text
    assert agent.api_key not in caplog.text


def _status_error(status: int, retries: str):
    import httpx
    import openai

    request = httpx.Request(
        "POST",
        "https://api.openai.com/v1/chat/completions",
        headers={"x-stainless-retry-count": retries},
    )
    return openai.APIStatusError(
        "refused", response=httpx.Response(status, request=request), body=None
    )


@pytest.mark.parametrize("status", [400, 401, 403, 404, 422, 429])
def test_first_attempt_client_error_is_a_zero_cost_refusal(status):
    import httpx

    request = httpx.Request("POST", "https://generativelanguage.googleapis.com/v1beta/x")
    plain = httpx.HTTPStatusError(
        "refused", request=request, response=httpx.Response(status, request=request)
    )
    expected = {"input_tokens": 0, "output_tokens": 0, "provider_rejection": {"status": status}}
    assert funded_client.refusal_usage(_status_error(status, "0")) == expected
    assert funded_client.refusal_usage(plain) == expected


def test_unknown_outcomes_keep_the_reservation():
    import httpx
    import openai

    request = httpx.Request("POST", "https://api.openai.com/v1/chat/completions")
    for exc in (
        _status_error(500, "0"),
        _status_error(429, "2"),
        openai.APITimeoutError(request=request),
        openai.APIConnectionError(request=request),
        RuntimeError("stream broke"),
    ):
        assert funded_client.refusal_usage(exc) is None


def test_finish_settles_a_refusal_at_zero_and_an_unknown_failure_as_uncertain(monkeypatch):
    from contextlib import contextmanager

    settled = []

    @contextmanager
    def session():
        yield Mock()

    monkeypatch.setattr(funded_client, "get_control_session", session)
    monkeypatch.setattr(
        funded_client,
        "settle_ai_call",
        lambda _session, call, usage, failed: settled.append((usage, failed)),
    )
    agent = AgentConfig(api_key="k", base_url=None, model="model", provider="openai")
    call = FundedCall(uuid.uuid4(), uuid.uuid4(), "lodge", agent)
    funded_client.finish(call, None, error=_status_error(400, "0"))
    funded_client.finish(call, None, error=RuntimeError("lost"))
    assert settled == [
        ({"input_tokens": 0, "output_tokens": 0, "provider_rejection": {"status": 400}}, True),
        (None, True),
    ]


@pytest.mark.asyncio
async def test_failed_request_hands_its_error_to_settlement(monkeypatch):
    agent = AgentConfig(api_key="platform", base_url=None, model="model", provider="openai")
    call = FundedCall(uuid.uuid4(), uuid.uuid4(), "lodge", agent)
    monkeypatch.setattr(funded_client, "admit", Mock(return_value=call))
    finish = Mock()
    monkeypatch.setattr(funded_client, "finish", finish)
    error = _status_error(400, "0")
    sdk = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=AsyncMock(side_effect=error))),
        close=AsyncMock(),
    )
    monkeypatch.setattr(clients, "make_async_chat_client", Mock(return_value=sdk))
    with pytest.raises(type(error)):
        await funded_client.FundedAsyncCompletions(agent, Mock()).create(model="model")
    finish.assert_called_once_with(call, None, error=error)
