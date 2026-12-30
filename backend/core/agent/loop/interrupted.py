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

# Before the second, third and fourth try of the same step.
STEP_RETRY_WAITS_S = (2.0, 10.0, 30.0)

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
