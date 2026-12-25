"""Funding for embedding requests without changing inputs or vector dimensions."""

from __future__ import annotations

import asyncio
from typing import Any

from backend.core.llm.config import AgentConfig
from backend.core.llm.funded_client import admit, finish, usage_dict
from backend.core.ops.usage_introspection import mark_usage_accounted


async def create_embeddings(client: Any, *, agent: AgentConfig, **kwargs: Any) -> Any:
    call = await asyncio.to_thread(admit, agent, purpose="embedding")
    if call is None:
        return await client.embeddings.create(**kwargs)
    from backend.core.llm.customer_endpoint_client import async_openai

    async with async_openai(api_key=call.agent.api_key, base_url=call.agent.base_url) as funded:
        try:
            response = await funded.embeddings.create(**kwargs)
        except BaseException as exc:
            await asyncio.to_thread(finish, call, None, error=exc)
            raise
        usage = usage_dict(response)
        if usage is not None and ("prompt_tokens" in usage or "total_tokens" in usage):
            usage = {
                **usage,
                "input_tokens": usage.get("prompt_tokens", usage.get("total_tokens")),
                "output_tokens": 0,
            }
        await asyncio.to_thread(finish, call, usage)
        mark_usage_accounted(getattr(response, "usage", None))
        return response
