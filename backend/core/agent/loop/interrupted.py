"""Model steps the provider cut short, which are safe to ask for again.

A tool only runs once its whole response has arrived, so a step that broke off
has changed nothing. Asking again costs a few seconds; ending the turn leaves a
person with half-built work because of one bad moment at the provider.
"""

from __future__ import annotations

from typing import Any

import httpx
import openai

from backend.core.agent.loop.responses_socket import ResponsesStreamStalled

# Before each further try of the same step, when the provider itself says it is
# failing. An outage lasts minutes, so the tries together outlast a short one.
STEP_RETRY_WAITS_S = (2.0, 10.0, 30.0, 60.0, 60.0, 60.0, 60.0)
# A provider that cannot be reached, or goes silent, may be a wrong address or a
# stall that already took minutes to notice, so the person hears of it sooner.
UNREACHABLE_RETRY_WAITS_S = STEP_RETRY_WAITS_S[:3]

_PROVIDER_FAULT_CODES = frozenset(
    {
        "internal_error",
        "internal_server_error",
        "overloaded_error",
        "server_error",
        "server_is_overloaded",
        "service_unavailable",
        "slow_down",
    }
)


class ResponsesInterrupted(RuntimeError):
    """The provider failed or hung up; the same request can succeed when repeated."""


def is_provider_fault(detail: Any) -> bool:
    """Whether an error event says the fault was the provider's, not the request's."""
    return isinstance(detail, dict) and bool(
        {str(detail.get("code") or ""), str(detail.get("type") or "")} & _PROVIDER_FAULT_CODES
    )


def step_retry_wait(exc: Exception, tries: int) -> float | None:
    """Seconds to wait before asking again after ``tries`` retries, or None to give up."""
    if not step_was_interrupted(exc):
        return None
    provider_failed = isinstance(exc, (ResponsesInterrupted, openai.InternalServerError))
    waits = STEP_RETRY_WAITS_S if provider_failed else UNREACHABLE_RETRY_WAITS_S
    return waits[tries] if tries < len(waits) else None


def step_was_interrupted(exc: Exception) -> bool:
    return isinstance(
        exc,
        (
            ResponsesInterrupted,
            ResponsesStreamStalled,
            openai.APIConnectionError,
            openai.InternalServerError,
            httpx.TransportError,
        ),
    )
