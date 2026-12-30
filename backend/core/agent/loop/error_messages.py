"""Operator-facing error message mapping for the core agent loop."""

from collections.abc import Mapping
from typing import Any

import openai

from backend.core.agent.loop.interrupted import step_was_interrupted
from backend.core.agent.loop.responses_socket import ResponsesStreamStalled
from backend.core.llm.chatgpt_codex import ChatGPTCodexAuthError
from backend.core.ops._text_redact import redact_text

# A turn that ends with neither final text nor an error is reported here, in
# one place, so the loop and the stream layer cannot drift into two different
# explanations of the same condition. The loop owns the richer variant (it
# knows whether tool work happened); the stream layer's
# ``ensure_terminal_feedback`` is the catch-all for every other way a turn can
# end silent.
EMPTY_RESPONSE_MESSAGE = "The agent finished without returning a response."
EMPTY_RESPONSE_DETAIL = "The run ended without a final answer or an error. Retry the message."
EMPTY_AFTER_TOOLS_MESSAGE = "The model returned an empty response after completing its tool work."
EMPTY_AFTER_TOOLS_DETAIL = (
    "The model produced neither text nor another tool call after the agent's "
    "bounded empty-response retries. The completed tool work remains in the conversation."
)
REPEATED_OUTPUT_MESSAGE = "The model's output collapsed into repetition and the turn was stopped."
REPEATED_OUTPUT_DETAIL = (
    "The stream was cut once its last lines were the same few short sentences "
    "over and over. The completed tool work remains in the conversation; send "
    "the request again."
)


CODEX_AUTH_REJECTED_MESSAGE = (
    "The ChatGPT Codex sign-in this workspace uses was rejected. "
    "An administrator must run `codex login` again on the Lodge server."
)
PROVIDER_KEY_REJECTED_MESSAGE = (
    "The AI provider rejected the API key this chat uses because it is expired, "
    "revoked, or invalid. Retrying will not help until the key is replaced. "
    "A Lodge administrator replaces the platform key under Admin > Providers. "
    "If your organization connected its own AI provider, an organization admin "
    "updates that key under Admin > AI."
)
STREAM_STALLED_MESSAGE = (
    "The model stopped sending output partway through its response, so the turn "
    "was ended instead of waiting. Completed tool work remains in the conversation; "
    "send the request again to continue."
)
PROVIDER_INTERRUPTED_MESSAGE = (
    "The AI provider kept failing partway through its answer, so the turn stopped. "
    "Everything done so far is saved; send the request again to continue."
)


def _agent_error_message(exc: Exception) -> str:
    if isinstance(exc, ChatGPTCodexAuthError):
        return CODEX_AUTH_REJECTED_MESSAGE
    if isinstance(exc, ResponsesStreamStalled):
        return STREAM_STALLED_MESSAGE
    if step_was_interrupted(exc):
        return PROVIDER_INTERRUPTED_MESSAGE
    if isinstance(exc, openai.AuthenticationError):
        return PROVIDER_KEY_REJECTED_MESSAGE
    from backend.core.ops.spend_gate import SpendLimitExceededError
    from backend.modules.metering.customer_ai import AINotConfiguredError

    if isinstance(exc, AINotConfiguredError):
        return exc.detail
    if isinstance(exc, SpendLimitExceededError):
        # The refusal's safe text: the exception names spend against a cap.
        return exc.refusal.client_message
    raw_message = str(exc).strip()
    normalized = raw_message.lower()
    if "prepayment credits are depleted" in normalized:
        return (
            "The selected model provider rejected the request because its "
            "prepayment credits are depleted."
        )
    if (
        "resource_exhausted" in normalized
        or "rate limit" in normalized
        or "quota" in normalized
        or "error code: 429" in normalized
        or "429 too many requests" in normalized
    ):
        return (
            "The selected model provider rejected the request because of a "
            "quota or rate-limit error."
        )
    return "The research agent encountered an internal error."


def agent_error_detail(exc: Exception) -> str:
    """The copyable technical detail shown under an agent error.

    A rejected provider key reports the provider host and its own error code
    and sentence, not the SDK's repr of the raw response body. Everything else
    keeps the raw exception so the friendly bucket never hides what failed.
    Both are scrubbed of credentials, since operators paste this text into
    support requests.
    """
    if isinstance(exc, openai.AuthenticationError):
        body = exc.body if isinstance(exc.body, Mapping) else {}
        provider_message = str(body.get("message") or "").strip() or "no message"
        provider_code = exc.code or "no code"
        host = exc.request.url.host or "the provider"
        detail = f"{host} answered HTTP {exc.status_code} ({provider_code}): {provider_message}"
    else:
        detail = f"{type(exc).__name__}: {exc}"
    return redact_text(detail, max_bytes=1200)


def agent_error_code(exc: Exception) -> dict[str, str]:
    """``code`` and ``settings_path`` for errors the client acts on.

    Same fields as the 409 an HTTP route answers with for an unconnected AI
    provider. A Free workspace out of AI (``free_ai_limit_reached``) carries
    the AI settings path too, where its own key takes over.
    """
    from backend.core.jobs.failure_codes import failure_code
    from backend.modules.metering.customer_ai import AI_SETTINGS_PATH

    if step_was_interrupted(exc):
        # The run is over, so the client must not wait to rejoin it.
        return {"code": "run_interrupted"}
    code = failure_code(exc)
    return {"code": code, "settings_path": AI_SETTINGS_PATH} if code is not None else {}


def terminal_goal_status_for_error(exc: Exception) -> str:
    """Map a structured provider failure to the durable goal terminal state."""
    from backend.core.ops.spend_gate import SpendLimitExceededError

    if getattr(exc, "status_code", None) == 429 or isinstance(exc, SpendLimitExceededError):
        return "usage_limited"
    return "blocked"


def parse_terminal_goal_error(event_data: Mapping[str, Any]) -> tuple[str, str]:
    """Return a validated durable-goal terminal state and audit reason."""
    requested_status = str(event_data.get("terminal_goal_status") or "blocked")
    status = requested_status if requested_status in {"blocked", "usage_limited"} else "blocked"
    reason = str(event_data.get("detail") or event_data.get("message") or "")
    return status, reason
