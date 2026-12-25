"""A rejected provider API key reads as an operator-actionable key problem.

Live failure (Nov 2026): the platform OpenAI key expired, and a customer's
chat showed "The research agent encountered an internal error" with the raw
``AuthenticationError: Error code: 401 - {...}`` body as its detail. The
message must say the key was rejected and who replaces it, and the detail
must name the provider and its own error code without the SDK repr.
"""

from __future__ import annotations

import httpx
import openai
import pytest

from backend.core.agent.loop.error_messages import (
    PROVIDER_KEY_REJECTED_MESSAGE,
    _agent_error_message,
    agent_error_code,
    agent_error_detail,
)

pytestmark = pytest.mark.unit


def _expired_key_error() -> openai.AuthenticationError:
    request = httpx.Request("POST", "https://api.openai.com/v1/responses")
    response = httpx.Response(
        401,
        request=request,
        json={
            "error": {
                "message": "Your API key has expired. Create a new API key to continue.",
                "type": "invalid_request_error",
                "code": "expired_secret_key",
                "param": None,
            },
            "status": 401,
        },
    )
    client = openai.OpenAI(api_key="sk-test", base_url="https://api.openai.com/v1")
    error = client._make_status_error_from_response(response)
    assert isinstance(error, openai.AuthenticationError)
    return error


def test_rejected_key_message_names_the_key_and_who_replaces_it() -> None:
    message = _agent_error_message(_expired_key_error())

    assert message == PROVIDER_KEY_REJECTED_MESSAGE
    assert "API key" in message
    assert "Admin > Providers" in message
    assert "Admin > AI." in message


def test_rejected_key_detail_is_the_provider_sentence_not_the_sdk_repr() -> None:
    detail = agent_error_detail(_expired_key_error())

    assert detail == (
        "api.openai.com answered HTTP 401 (expired_secret_key): "
        "Your API key has expired. Create a new API key to continue."
    )
    assert "{" not in detail
    assert "AuthenticationError" not in detail


def test_rejected_key_carries_no_customer_settings_code() -> None:
    # A platform key is not something the workspace can fix in AI settings,
    # so the card must not send the operator there by code.
    assert agent_error_code(_expired_key_error()) == {}


def test_other_errors_keep_the_raw_detail() -> None:
    detail = agent_error_detail(RuntimeError("socket closed"))

    assert detail == "RuntimeError: socket closed"
