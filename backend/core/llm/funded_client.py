"""Request-boundary funding for synchronous and streaming chat clients."""

from __future__ import annotations

import asyncio
import json
import logging
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import httpx

from backend.core.db.session import get_control_session
from backend.core.llm.config import AgentConfig
from backend.core.middleware.project_context import get_project_id
from backend.core.middleware.tenant_context import get_tenant_id
from backend.core.ops.usage_introspection import mark_usage_accounted
from backend.modules.metering.admission import AdmissionRefused
from backend.modules.metering.ai_funding import (
    FREE_AI_LIMIT_REACHED,
    TRIAL_AI_LIMIT_REACHED,
    FundedCall,
    admit_ai_call,
    settle_ai_call,
)

logger = logging.getLogger(__name__)


_active_funding: ContextVar[FundedCall | None] = ContextVar("active_ai_funding", default=None)


@contextmanager
def funding_scope(call: FundedCall):
    token = _active_funding.set(call)
    try:
        yield
    finally:
        _active_funding.reset(token)


async def funded_continuation(operation, *, purpose: str):
    parent = _active_funding.get()
    if parent is None:
        return await operation()

    def reserve_continuation():
        from backend.modules.metering.ai_funding import admit_ai_continuation

        with get_control_session() as session:
            call = admit_ai_continuation(session, parent, purpose=purpose)
            session.commit()
            return call

    call = await asyncio.to_thread(reserve_continuation)
    try:
        result = await operation()
    except BaseException as exc:
        await asyncio.to_thread(finish, call, None, error=exc)
        raise
    await asyncio.to_thread(finish, call, getattr(result, "usage", None))
    mark_usage_accounted(getattr(result, "usage", None))
    return result


def admit(
    agent: AgentConfig, *, purpose: str = "chat", requests: int = 1, requires_tools: bool = False
) -> FundedCall | None:
    tenant_id = get_tenant_id()
    if tenant_id is None:
        return None
    with get_control_session() as session:
        try:
            call = admit_ai_call(
                session,
                tenant_id=tenant_id,
                project_id=get_project_id(),
                agent=agent,
                purpose=purpose,
                requests=requests,
                requires_tools=requires_tools,
            )
        except AdmissionRefused as exc:
            from backend.core.ops.spend_gate import (
                FREE_AI_SCOPE,
                TRIAL_AI_SCOPE,
                SpendLimitExceededError,
                SpendRefusal,
            )
            from backend.modules.analytics import events as analytics_events
            from backend.modules.metering.ai_funding import MODEL_NOT_INCLUDED, ChatFunding
            from backend.modules.metering.customer_ai import (
                AI_NOT_CONFIGURED,
                AINotConfiguredError,
                not_configured_message,
            )

            analytics_events.ai_refused(tenant_id=tenant_id, reason=exc.reason, metric=exc.metric)
            if exc.reason == AI_NOT_CONFIGURED:
                capability = "embedding" if purpose.startswith("embedding") else "AI model"
                raise AINotConfiguredError(capability, not_configured_message(capability)) from exc
            if exc.reason == MODEL_NOT_INCLUDED:
                # The chosen model is outside the organization's Lodge credits and
                # no key of its own can pay: say which models are covered.
                message = ChatFunding(session, tenant_id).uncovered_message(
                    agent.provider, agent.model
                )
                raise AINotConfiguredError("AI model", message) from exc
            if exc.reason in (FREE_AI_LIMIT_REACHED, TRIAL_AI_LIMIT_REACHED):
                trial = exc.reason == TRIAL_AI_LIMIT_REACHED
                raise SpendLimitExceededError(
                    SpendRefusal(
                        scope=TRIAL_AI_SCOPE if trial else FREE_AI_SCOPE,
                        metric="ai_requests",
                        period="monthly",
                        detail=(
                            f"The {'Growth trial' if trial else 'Free plan'}'s monthly AI "
                            "is used and no key of its own can pay."
                        ),
                    )
                ) from exc
            raise SpendLimitExceededError(
                SpendRefusal(
                    scope="quota",
                    metric="ai_requests",
                    period="monthly",
                    detail=f"AI request refused: {exc.reason}",
                )
            ) from exc
        session.commit()
        return call


def finish(
    call: FundedCall,
    usage: dict[str, Any] | None,
    *,
    failed: bool = False,
    error: BaseException | None = None,
) -> None:
    """Settle a funded call. Pass the ``error`` a failed request raised.

    A refused request settles at zero; any other failure without usage keeps
    its reservation as uncertain.
    """
    if error is not None:
        failed = True
        usage = usage if usage is not None else refusal_usage(error)
    try:
        with get_control_session() as session:
            settle_ai_call(session, call, usage, failed=failed)
            session.commit()
    except Exception:
        # The durable reservation still holds capacity. Keep the complete
        # provider usage in the operational error record for reconciliation;
        # an accounting outage must not discard an accepted model response.
        logger.exception(
            "AI settlement failed; reservation retained admission=%s tenant=%s usage=%s",
            call.admission_id,
            call.tenant_id,
            json.dumps(usage, default=str),
        )


def refusal_usage(error: BaseException) -> dict[str, Any] | None:
    """Zero usage when the provider refused the request, None when the outcome is unknown.

    A 4xx response means the provider rejected the request without running the
    model, so nothing was billed. The refusal must cover every attempt: an SDK
    request (OpenAI, Anthropic) reports its retries in ``x-stainless-retry-count``,
    and a retried attempt may have timed out after the model ran. A plain httpx
    caller has no such header and must retry only after a status response, as
    ``async_httpx_request_with_retries`` does by default. Timeouts, dropped
    connections and cancellations carry no response and stay unknown.
    """
    response = getattr(error, "response", None)
    if not isinstance(response, httpx.Response) or not 400 <= response.status_code < 500:
        return None
    try:
        retries = response.request.headers.get("x-stainless-retry-count", "0")
    except RuntimeError:  # a response built without its request
        return None
    if retries != "0":
        return None
    return {
        "input_tokens": 0,
        "output_tokens": 0,
        "provider_rejection": {"status": response.status_code},
    }


def usage_dict(response: Any) -> dict[str, Any] | None:
    usage = getattr(response, "usage", None)
    if usage is None:
        return None

    def plain(value: Any) -> Any:
        if isinstance(value, dict):
            return {key: plain(item) for key, item in value.items() if key != "_lodge_accounted"}
        if isinstance(value, SimpleNamespace):
            return plain(vars(value))
        if isinstance(value, list):
            return [plain(item) for item in value]
        if hasattr(value, "model_dump"):
            return plain(value.model_dump())
        return value

    return plain(usage)


class FundedAsyncCompletions:
    def __init__(
        self, agent: AgentConfig, original: Any, *, timeout: float | httpx.Timeout | None = None
    ) -> None:
        self.agent, self.original, self.timeout = agent, original, timeout

    async def create(self, **kwargs: Any) -> Any:
        agent = self.agent
        if kwargs.get("model", agent.model) != agent.model:
            agent = replace(agent, model=kwargs["model"])
        call = await asyncio.to_thread(admit, agent, requires_tools=bool(kwargs.get("tools")))
        if call is None:
            return await self.original.chat.completions.create(**kwargs)
        from backend.core.llm.client import make_async_chat_client

        client = make_async_chat_client(call.agent, funded=False, timeout=self.timeout)
        args = {**kwargs, "model": call.agent.model}
        if args.get("stream"):
            args["stream_options"] = {**(args.get("stream_options") or {}), "include_usage": True}
        try:
            response = await client.chat.completions.create(**args)
        except BaseException as exc:
            await asyncio.to_thread(finish, call, None, error=exc)
            await _close_async(client)
            raise
        if args.get("stream"):
            return self._stream(response, client, call)
        try:
            await asyncio.to_thread(finish, call, usage_dict(response))
            mark_usage_accounted(getattr(response, "usage", None))
            return response
        finally:
            await _close_async(client)

    async def _stream(self, response: Any, client: Any, call: FundedCall) -> Any:
        usage = None
        failed = True
        try:
            async for chunk in response:
                usage = usage_dict(chunk) or usage
                mark_usage_accounted(getattr(chunk, "usage", None))
                yield chunk
            failed = False
        finally:
            try:
                await asyncio.shield(asyncio.to_thread(finish, call, usage, failed=failed))
            finally:
                await _close_async(response)
                await _close_async(client)


async def _close_async(client: Any) -> None:
    close = getattr(client, "close", None) or getattr(client, "aclose", None)
    if close is not None:
        try:
            await close()
        except Exception:
            logger.exception("AI transport cleanup failed")


class FundedSyncCompletions:
    def __init__(self, agent: AgentConfig, original: Any, timeout: float | None) -> None:
        self.agent, self.original, self.timeout = agent, original, timeout

    def create(self, **kwargs: Any) -> Any:
        agent = self.agent
        if kwargs.get("model", agent.model) != agent.model:
            agent = replace(agent, model=kwargs["model"])
        call = admit(agent, requires_tools=bool(kwargs.get("tools")))
        if call is None:
            return self.original.chat.completions.create(**kwargs)
        from backend.core.llm.client import make_sync_chat_client

        client = make_sync_chat_client(call.agent, timeout=self.timeout, funded=False)
        args = {**kwargs, "model": call.agent.model}
        if args.get("stream"):
            args["stream_options"] = {**(args.get("stream_options") or {}), "include_usage": True}
        try:
            response = client.chat.completions.create(**args)
        except BaseException as exc:
            finish(call, None, error=exc)
            _close_sync(client)
            raise
        if args.get("stream"):
            return self._stream(response, client, call)
        try:
            finish(call, usage_dict(response))
            mark_usage_accounted(getattr(response, "usage", None))
            return response
        finally:
            _close_sync(client)

    def _stream(self, response: Any, client: Any, call: FundedCall) -> Any:
        usage = None
        failed = True
        try:
            for chunk in response:
                usage = usage_dict(chunk) or usage
                mark_usage_accounted(getattr(chunk, "usage", None))
                yield chunk
            failed = False
        finally:
            try:
                finish(call, usage, failed=failed)
            finally:
                _close_sync(response)
                _close_sync(client)


def _close_sync(client: Any) -> None:
    close = getattr(client, "close", None)
    if close is not None:
        try:
            close()
        except Exception:
            logger.exception("AI transport cleanup failed")


class FundedClient:
    """Keep the original SDK interface while gating each chat request."""

    def __init__(self, original: Any, completions: Any) -> None:
        self.original = original
        self.chat = SimpleNamespace(completions=completions)

    def __getattr__(self, name: str) -> Any:
        return getattr(self.original, name)
