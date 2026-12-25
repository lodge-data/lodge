"""Persist the funding identity of remote embedding batches across polling."""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from contextlib import asynccontextmanager

from sqlmodel import select

from backend.core.db.session import get_control_session
from backend.core.llm.config import AgentConfig
from backend.core.llm.customer_endpoint_client import async_openai
from backend.core.llm.funded_client import admit, finish
from backend.core.middleware.tenant_context import get_tenant_id
from backend.models.usage.admissions import UsageAdmission
from backend.modules.metering.ai_funding import FundedCall, funding_credentials

logger = logging.getLogger(__name__)


def _bind_batch(call, job_id):
    with get_control_session() as session:
        row = session.exec(
            select(UsageAdmission)
            .where(
                UsageAdmission.id == call.admission_id,
                UsageAdmission.tenant_id == call.tenant_id,
            )
            .with_for_update()
        ).one()
        if row.details.get("batch_id") not in (None, job_id):
            raise ValueError("Admission already belongs to another batch")
        row.details = {**row.details, "batch_id": job_id}
        session.commit()


async def submit_funded_batch(agent, original, texts, custom_ids, submit):
    if not texts or len(texts) != len(custom_ids) or len(custom_ids) != len(set(custom_ids)):
        raise ValueError("A batch requires nonempty inputs and one unique id per input")
    if len(texts) > 50_000:
        raise ValueError("A batch may contain at most 50,000 requests")
    call = await asyncio.to_thread(admit, agent, purpose="embedding_batch", requests=len(texts))
    if call is None:
        return await submit(texts, custom_ids, client=original)
    try:
        async with async_openai(api_key=call.agent.api_key, base_url=call.agent.base_url) as client:
            job = await submit(
                texts, custom_ids, client=client, funding_admission_id=str(call.admission_id)
            )
        job.funding_admission_id = str(call.admission_id)
        try:
            await asyncio.to_thread(_bind_batch, call, job.job_id)
        except Exception:
            # The remote batch already exists. Its signed-in provider metadata
            # binds it to this durable admission for recovery on the next poll.
            logger.exception(
                "Accepted batch binding unavailable admission=%s batch=%s",
                call.admission_id,
                job.job_id,
            )
        return job
    except BaseException as exc:
        await asyncio.to_thread(finish, call, None, error=exc)
        raise


def _resume_call(job) -> tuple[FundedCall, bool]:
    with get_control_session() as session:
        row = session.exec(
            select(UsageAdmission).where(
                UsageAdmission.id == uuid.UUID(job.funding_admission_id),
                UsageAdmission.tenant_id == get_tenant_id(),
            )
        ).one()
        if row.details.get("batch_id") not in (None, job.job_id) or row.tenant_id is None:
            raise ValueError("Batch funding identity does not match")
        provider = row.details["provider"]
        key, base = funding_credentials(session, row.tenant_id, row.payer, provider)
        return FundedCall(
            row.id,
            row.tenant_id,
            row.payer,
            AgentConfig(
                api_key=key,
                base_url=base,
                model=row.details["model"],
                provider=provider,
            ),
        ), row.details.get("batch_id") is not None


@asynccontextmanager
async def batch_client(original, job):
    if job.funding_admission_id is None:
        yield original, None
        return
    call, bound = await asyncio.to_thread(_resume_call, job)
    async with async_openai(api_key=call.agent.api_key, base_url=call.agent.base_url) as client:
        if not bound:
            remote = await client.batches.retrieve(job.job_id)
            if (remote.metadata or {}).get("lodge_admission_id") != str(call.admission_id):
                raise ValueError("Remote batch does not belong to this admission")
            await asyncio.to_thread(_bind_batch, call, job.job_id)
        yield client, call


async def settle_batch(call, entries, total_requests, *, receipt=None):
    if call is None:
        return
    details = []
    tokens = 0
    complete = total_requests is not None and len(entries) == total_requests
    ids = set()
    for entry in entries:
        custom_id = entry.get("custom_id")
        if custom_id in ids:
            complete = False
        ids.add(custom_id)
        usage = entry.get("response", {}).get("body", {}).get("usage")
        details.append({"custom_id": custom_id, "usage": usage})
        if not isinstance(usage, dict) or "prompt_tokens" not in usage:
            complete = False
        else:
            tokens += int(usage["prompt_tokens"])
    # Preserve every provider receipt even when a partial/error output cannot
    # establish the final charge. Missing token totals retain the reservation.
    usage = {"batch_usage": details, "batch_receipt": receipt}
    if complete:
        usage.update(input_tokens=tokens, output_tokens=0)
    await asyncio.to_thread(finish, call, usage)


async def settle_terminal_batch(client, call, batch):
    if call is None:
        return
    entries = []
    if batch.output_file_id:
        content = await client.files.content(batch.output_file_id)
        entries = [
            json.loads(line) for line in content.read().decode().splitlines() if line.strip()
        ]
    completed = batch.request_counts.completed if batch.request_counts is not None else None
    await settle_batch(call, entries, completed, receipt=batch.model_dump())
