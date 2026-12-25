"""Remote batch receipts retain costs, ownership, and recovery evidence."""

import json
import uuid
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from backend.core.embeddings import batch_funding
from backend.core.embeddings.base import BatchEmbeddingJob
from backend.core.llm.config import AgentConfig
from backend.modules.metering.ai_funding import FundedCall


@pytest.mark.asyncio
async def test_accepted_batch_survives_binding_outage_with_remote_recovery_identity(monkeypatch):
    agent = AgentConfig(
        api_key="customer-secret", base_url=None, model="embedding", provider="openai"
    )
    call = FundedCall(uuid.uuid4(), uuid.uuid4(), "customer", agent)
    monkeypatch.setattr(batch_funding, "admit", Mock(return_value=call))
    monkeypatch.setattr(batch_funding, "_bind_batch", Mock(side_effect=RuntimeError("offline")))
    finish = Mock()
    monkeypatch.setattr(batch_funding, "finish", finish)
    sdk = object()

    @asynccontextmanager
    async def client(**kwargs):
        assert kwargs["api_key"] == "customer-secret"
        yield sdk

    monkeypatch.setattr(batch_funding, "async_openai", client)
    submit = AsyncMock(
        return_value=BatchEmbeddingJob(job_id="batch-owned", provider="openai", total_requests=1)
    )
    texts = ["complete " * 10000]
    job = await batch_funding.submit_funded_batch(agent, object(), texts, ["input-1"], submit)
    assert job.funding_admission_id == str(call.admission_id)
    assert submit.call_args.args[0] is texts
    assert submit.call_args.kwargs["funding_admission_id"] == str(call.admission_id)
    assert submit.call_args.kwargs["client"] is sdk
    finish.assert_not_called()


@pytest.mark.asyncio
async def test_expired_batch_charges_completed_requests_and_keeps_receipt(monkeypatch):
    entry = {"custom_id": "done", "response": {"body": {"usage": {"prompt_tokens": 17}}}}
    client = SimpleNamespace(
        files=SimpleNamespace(
            content=AsyncMock(return_value=SimpleNamespace(read=lambda: json.dumps(entry).encode()))
        )
    )
    receipt = {"id": "batch", "status": "expired", "request_counts": {"completed": 1, "failed": 1}}
    batch = SimpleNamespace(
        output_file_id="output",
        request_counts=SimpleNamespace(completed=1),
        model_dump=lambda: receipt,
    )
    finish = Mock()
    monkeypatch.setattr(batch_funding, "finish", finish)
    call = object()
    await batch_funding.settle_terminal_batch(client, call, batch)
    actual = finish.call_args.args[1]
    assert actual["input_tokens"] == 17
    assert actual["output_tokens"] == 0
    assert actual["batch_receipt"] == receipt
    assert actual["batch_usage"] == [{"custom_id": "done", "usage": {"prompt_tokens": 17}}]


@pytest.mark.asyncio
async def test_incomplete_batch_retains_known_receipts_without_claiming_zero(monkeypatch):
    finish = Mock()
    monkeypatch.setattr(batch_funding, "finish", finish)
    entries = [{"custom_id": "known", "response": {"body": {"usage": {"prompt_tokens": 17}}}}]
    await batch_funding.settle_batch(object(), entries, 2)
    actual = finish.call_args.args[1]
    assert "input_tokens" not in actual
    assert actual["batch_usage"][0]["usage"]["prompt_tokens"] == 17


@pytest.mark.asyncio
async def test_invalid_batch_is_rejected_before_reserving_funds(monkeypatch):
    admit = Mock()
    monkeypatch.setattr(batch_funding, "admit", admit)
    with pytest.raises(ValueError):
        await batch_funding.submit_funded_batch(
            None, None, ["a", "b"], ["same", "same"], AsyncMock()
        )
    admit.assert_not_called()
