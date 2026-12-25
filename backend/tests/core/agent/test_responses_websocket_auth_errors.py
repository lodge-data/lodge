"""A rejected Codex login on the WebSocket path reads as a login problem.

Live failure: an expired ChatGPT Codex token made the Responses WebSocket
handshake fail with ``websockets.exceptions.InvalidStatus ... HTTP 401``, and
the chat showed "The research agent encountered an internal error". The HTTP
transport already maps 401 to ``ChatGPTCodexAuthError`` ("Run codex login
again"); the socket must say the same, and the chat must show it.
"""

from __future__ import annotations

from http import HTTPStatus

import pytest
from websockets.asyncio.server import ServerConnection, serve
from websockets.exceptions import InvalidStatus
from websockets.http11 import Request, Response

from backend.core.agent.loop import responses_session
from backend.core.agent.loop.error_messages import (
    CODEX_AUTH_REJECTED_MESSAGE,
    _agent_error_message,
)
from backend.core.agent.loop.responses_session import ResponsesWebSocketSession
from backend.core.llm.chatgpt_codex import ChatGPTCodexAuthError

pytestmark = pytest.mark.unit


def _rejecting(status: HTTPStatus):
    def process_request(connection: ServerConnection, request: Request) -> Response:
        return connection.respond(status, "token rejected\n")

    return process_request


async def _handler(socket: ServerConnection) -> None:  # pragma: no cover - never reached
    await socket.close()


def _session(port: int, provider: str) -> ResponsesWebSocketSession:
    return ResponsesWebSocketSession(
        api_key="test-key",
        base_url=f"http://127.0.0.1:{port}/v1",
        provider=provider,
        model="gpt-test",
        instructions="Work.",
        prompt_cache_key="conversation-auth",
        compact_threshold=90_000,
        supports_reasoning=True,
    )


@pytest.fixture(autouse=True)
def _no_codex_auth_file(monkeypatch: pytest.MonkeyPatch) -> None:
    # The chatgpt_codex headers read ~/.codex/auth.json; the handshake under
    # test is rejected by the local server regardless of what is sent.
    monkeypatch.setattr(
        responses_session,
        "response_headers",
        lambda **_: {"Authorization": "Bearer rejected"},
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [HTTPStatus.UNAUTHORIZED, HTTPStatus.FORBIDDEN])
async def test_codex_socket_handshake_rejection_raises_codex_auth_error(
    status: HTTPStatus,
) -> None:
    async with serve(_handler, "127.0.0.1", 0, process_request=_rejecting(status)) as server:
        session = _session(server.sockets[0].getsockname()[1], "chatgpt_codex")
        stream = await session.create_stream(
            messages=[{"role": "user", "content": "hello"}],
            tools=[],
            max_output_tokens=1_000,
        )
        with pytest.raises(ChatGPTCodexAuthError) as raised:
            async for _ in stream:
                pass
        await session.close()

    assert "codex login" in str(raised.value)
    assert str(int(status)) in str(raised.value)
    # Not the transport-unavailable error: that one triggers the HTTP
    # fallback, which would only repeat the same rejection.
    assert isinstance(raised.value.__cause__, InvalidStatus)


@pytest.mark.asyncio
async def test_non_codex_provider_keeps_the_transport_error() -> None:
    async with serve(
        _handler, "127.0.0.1", 0, process_request=_rejecting(HTTPStatus.UNAUTHORIZED)
    ) as server:
        session = _session(server.sockets[0].getsockname()[1], "openai")
        with pytest.raises(InvalidStatus):
            await session._connect()
        await session.close()


@pytest.mark.asyncio
async def test_codex_server_error_is_not_reported_as_a_login_problem() -> None:
    async with serve(
        _handler,
        "127.0.0.1",
        0,
        process_request=_rejecting(HTTPStatus.INTERNAL_SERVER_ERROR),
    ) as server:
        session = _session(server.sockets[0].getsockname()[1], "chatgpt_codex")
        with pytest.raises(InvalidStatus):
            await session._connect()
        await session.close()


def test_chat_error_message_names_the_codex_login_action() -> None:
    message = _agent_error_message(
        ChatGPTCodexAuthError(
            "ChatGPT Codex token was rejected (HTTP 401). Run `codex login` again."
        )
    )

    assert message == CODEX_AUTH_REJECTED_MESSAGE
    assert "codex login" in message
    assert "internal error" not in message
