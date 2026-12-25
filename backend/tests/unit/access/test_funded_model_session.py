"""A funding-policy transition must not reuse another payer's credentials."""

import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from backend.core.agent.loop import funded_session, model_session
from backend.core.llm import client as clients
from backend.core.llm.config import AgentConfig
from backend.core.ops.usage_introspection import extract_usage_details
from backend.modules.metering.ai_funding import FundedCall


@pytest.mark.asyncio
async def test_removing_funding_restores_original_route_and_full_history(monkeypatch):
    async def chunks():
        yield SimpleNamespace(usage=SimpleNamespace(prompt_tokens=10, completion_tokens=2))

    def session():
        return SimpleNamespace(close=AsyncMock(), create_stream=AsyncMock(side_effect=chunks))

    # create_stream accepts the full normal request arguments.
    async def stream(**kwargs):
        return chunks()

    original, customer, restored = session(), session(), session()
    customer.create_stream.side_effect = stream
    restored.create_stream.side_effect = stream
    factory = Mock(side_effect=[customer, restored])
    monkeypatch.setattr(model_session, "create_model_session", factory)
    monkeypatch.setattr(
        clients, "make_async_chat_client", Mock(return_value=SimpleNamespace(close=AsyncMock()))
    )
    customer_agent = AgentConfig(
        api_key="customer-key", provider="openai", model="customer-model", base_url=None
    )
    call = FundedCall(uuid.uuid4(), uuid.uuid4(), "customer", customer_agent)
    monkeypatch.setattr(funded_session, "admit", Mock(side_effect=[call, None]))
    monkeypatch.setattr(funded_session, "finish", Mock())
    options = dict(
        api_key="original-key",
        base_url=None,
        provider="openai",
        model="original-model",
        client_type="openai_compat",
        supports_reasoning=False,
        supports_vision=False,
        client=Mock(),
        checkpoint_state={"response_id": "old-provider-state"},
    )
    wrapped = funded_session.FundedModelSession(original, options)
    messages = [{"role": "user", "content": "full history " * 1000}]
    first = await wrapped.create_stream(messages=messages, tools=[], max_output_tokens=50000)
    receipts = [chunk async for chunk in first]
    assert extract_usage_details(receipts[0].usage).accounted
    second = await wrapped.create_stream(messages=messages, tools=[], max_output_tokens=50000)
    assert not extract_usage_details([chunk async for chunk in second][0].usage).accounted
    assert factory.call_args.kwargs["api_key"] == "original-key"
    assert factory.call_args.kwargs["model"] == "original-model"
    assert factory.call_args.kwargs["checkpoint_state"] is None
    assert restored.create_stream.call_args.kwargs["messages"] is messages
    assert restored.create_stream.call_args.kwargs["max_output_tokens"] == 50000
    customer.close.assert_awaited_once()
    await wrapped.close()


@pytest.mark.asyncio
async def test_a_stream_resumed_and_closed_from_other_tasks_keeps_its_funding_scope(monkeypatch):
    """Each pull runs under the call's funding; closing from another task settles cleanly.

    A run's consumer can be cancelled or replaced, so the generator is resumed and
    closed in a context other than the one that started it. Holding the funding
    ContextVar across a yield failed there with "created in a different Context".
    """
    import asyncio

    from backend.core.llm import funded_client

    seen = []

    async def chunks():
        for index in range(3):
            seen.append(funded_client._active_funding.get())
            yield SimpleNamespace(usage=None, index=index)

    async def stream(**kwargs):
        return chunks()

    customer = SimpleNamespace(close=AsyncMock(), create_stream=AsyncMock(side_effect=stream))
    monkeypatch.setattr(model_session, "create_model_session", Mock(return_value=customer))
    monkeypatch.setattr(
        clients, "make_async_chat_client", Mock(return_value=SimpleNamespace(close=AsyncMock()))
    )
    agent = AgentConfig(api_key="k", provider="openai", model="m", base_url=None)
    call = FundedCall(uuid.uuid4(), uuid.uuid4(), "lodge", agent)
    monkeypatch.setattr(funded_session, "admit", Mock(return_value=call))
    settled = Mock()
    monkeypatch.setattr(funded_session, "finish", settled)
    wrapped = funded_session.FundedModelSession(
        SimpleNamespace(close=AsyncMock()),
        dict(
            api_key="o",
            base_url=None,
            provider="openai",
            model="o",
            client_type="openai_compat",
            supports_reasoning=False,
            supports_vision=False,
        ),
    )
    funded = await wrapped.create_stream(messages=[], tools=[])

    first = await asyncio.create_task(funded.__anext__())
    second = await asyncio.create_task(funded.__anext__())
    await asyncio.create_task(funded.aclose())

    assert (first.index, second.index) == (0, 1)
    assert seen == [call, call]
    assert funded_client._active_funding.get() is None
    settled.assert_called_once_with(call, None, failed=True)
