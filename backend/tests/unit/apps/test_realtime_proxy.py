"""The API carries collaboration sockets to the realtime service unchanged."""

from __future__ import annotations

import threading
from collections.abc import Iterator

import pytest
from fastapi import FastAPI
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect
from websockets.sync.server import ServerConnection, serve

from backend.api.realtime.proxy import router
from backend.config import settings

pytestmark = pytest.mark.unit


@pytest.fixture
def client() -> TestClient:
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


@pytest.fixture
def service_url() -> Iterator[str]:
    def echo(connection: ServerConnection) -> None:
        for message in connection:
            if message == "refuse":
                connection.close(4401, "refused")
                return
            connection.send(message)

    with serve(echo, "127.0.0.1", 0) as server:
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        yield f"ws://127.0.0.1:{server.socket.getsockname()[1]}"
        server.shutdown()
        thread.join()


def test_frames_and_close_codes_pass_through(
    client: TestClient, service_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "realtime_proxy_url", service_url)

    with client.websocket_connect("/realtime-collab") as socket:
        socket.send_bytes(b"\x00\x01")
        assert socket.receive_bytes() == b"\x00\x01"
        socket.send_text("hello")
        assert socket.receive_text() == "hello"
        socket.send_text("refuse")
        with pytest.raises(WebSocketDisconnect) as closed:
            socket.receive_text()
    assert closed.value.code == 4401


def test_an_unreachable_service_asks_the_browser_to_retry(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "realtime_proxy_url", "ws://127.0.0.1:1")

    with client.websocket_connect("/realtime-collab") as socket:
        with pytest.raises(WebSocketDisconnect) as closed:
            socket.receive_text()
    assert closed.value.code == 1013


def test_a_stack_with_its_own_gateway_refuses_the_socket(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "realtime_proxy_url", "")

    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/realtime-collab"):
            pass
