"""Select funding for each model turn, retaining complete host history on changes."""

from __future__ import annotations

import asyncio
from typing import Any

from backend.core.llm.config import AgentConfig
from backend.core.llm.funded_client import admit, finish, funding_scope, usage_dict
from backend.core.ops.usage_introspection import mark_usage_accounted


class FundedModelSession:
    def __init__(self, original: Any, options: dict[str, Any]) -> None:
        self.current = original
        self.options = options
        self.client: Any = None
        self.identity: tuple[str, str, str, str | None] | None = None
        self.agent = AgentConfig(
            api_key=options["api_key"],
            base_url=options["base_url"],
            provider=options["provider"],
            model=options["model"],
            client_type=options["client_type"],
            supports_reasoning=options["supports_reasoning"],
            supports_vision=options["supports_vision"],
            user_id=options.get("user_id"),
            conversation_id=options.get("conversation_id"),
        )

    @property
    def manages_context(self) -> bool:
        return bool(self.current.manages_context)

    async def create_stream(self, **kwargs: Any) -> Any:
        call = await asyncio.to_thread(admit, self.agent, requires_tools=bool(kwargs.get("tools")))
        if call is None:
            if self.identity is not None:
                await self.close()
                from backend.core.agent.loop.model_session import create_model_session

                self.current = create_model_session(
                    **{**self.options, "checkpoint_state": None, "funded": False}
                )
                self.identity = None
            return await self.current.create_stream(**kwargs)
        agent = call.agent
        identity = (agent.provider, agent.model, agent.api_key, agent.base_url)
        try:
            if identity != self.identity:
                await self.close()
                from backend.core.agent.loop.model_session import create_model_session
                from backend.core.llm.client import make_async_chat_client

                self.client = make_async_chat_client(agent, funded=False)
                self.current = create_model_session(
                    **{
                        **self.options,
                        "client": lambda: self.client,
                        "api_key": agent.api_key,
                        "base_url": agent.base_url,
                        "provider": agent.provider,
                        "model": agent.model,
                        "client_type": agent.client_type,
                        "supports_reasoning": agent.supports_reasoning,
                        # Response ids and opaque provider state belong to one payer.
                        # The caller supplies the complete host messages for replay.
                        "checkpoint_state": None,
                        "funded": False,
                    }
                )
                self.identity = identity
            with funding_scope(call):
                stream = await self.current.create_stream(**kwargs)
        except BaseException as exc:
            await asyncio.to_thread(finish, call, None, error=exc)
            raise
        return self._stream(stream, call)

    async def _stream(self, stream: Any, call: Any) -> Any:
        usage = None
        failed = True
        iterator = stream.__aiter__()
        try:
            while True:
                # Each resume of this generator can run in another task's context
                # (a consumer that is cancelled or replaced), so the funding scope is
                # set and reset around one pull, never held across a yield.
                with funding_scope(call):
                    try:
                        chunk = await iterator.__anext__()
                    except StopAsyncIteration:
                        break
                usage = usage_dict(chunk) or usage
                mark_usage_accounted(getattr(chunk, "usage", None))
                yield chunk
            failed = False
        finally:
            await asyncio.shield(asyncio.to_thread(finish, call, usage, failed=failed))

    async def close(self) -> None:
        await self.current.close()
        if self.client is not None:
            close = getattr(self.client, "close", None)
            if close is not None:
                await close()
            self.client = None

    async def reset_context(self) -> None:
        await self.current.reset_context()

    def checkpoint_state(self) -> dict[str, Any] | None:
        # Payer credentials are resolved again on resume; never persist secrets
        # or a response chain that could be replayed under another account.
        return None if self.identity is not None else self.current.checkpoint_state()
