"""Bounded workbook inputs are refused before the application parses them."""

import asyncio
from contextlib import suppress

import pytest

from backend.core.middleware import workbook_request_limits as limits


def scope(path, *, headers=(), method="POST"):
    return {"type": "http", "path": path, "method": method, "headers": list(headers)}


async def invoke(middleware, request_scope, messages):
    received = iter(messages)
    sent = []

    async def receive():
        return next(received)

    async def send(message):
        sent.append(message)

    await middleware(request_scope, receive, send)
    return sent


def app_for(calls):
    async def app(_scope, receive, send):
        body = bytearray()
        while True:
            message = await receive()
            body.extend(message.get("body", b""))
            if not message.get("more_body", False):
                break
        calls.append(bytes(body))
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    return app


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "path",
    [
        "/api/app-workspaces/capabilities",
        "/api/spreadsheet-workspaces/any-id/actions",
    ],
)
async def test_content_length_refuses_without_reading_or_calling_app(monkeypatch, path):
    monkeypatch.setattr(limits, "_MAX_BODY_BYTES", 4)
    calls = []
    middleware = limits.WorkbookRequestLimitMiddleware(app_for(calls))
    sent = await invoke(middleware, scope(path, headers=[(b"content-length", b"5")]), [])
    assert sent[0]["status"] == 413
    assert calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize("headers", [[], [(b"content-length", b"2")]])
async def test_streamed_body_refuses_before_calling_app_even_with_forged_length(
    monkeypatch, headers
):
    monkeypatch.setattr(limits, "_MAX_BODY_BYTES", 4)
    calls = []
    middleware = limits.WorkbookRequestLimitMiddleware(app_for(calls))
    sent = await invoke(
        middleware,
        scope("/api/app-workspaces/capabilities", headers=headers),
        [
            {"type": "http.request", "body": b"12", "more_body": True},
            {"type": "http.request", "body": b"345", "more_body": False},
        ],
    )
    assert sent[0]["status"] == 413
    assert calls == []


@pytest.mark.asyncio
async def test_excessively_fragmented_body_is_refused_without_calling_app(monkeypatch):
    monkeypatch.setattr(limits, "_MAX_BODY_MESSAGES", 2)
    calls = []
    sent = await invoke(
        limits.WorkbookRequestLimitMiddleware(app_for(calls)),
        scope("/api/app-workspaces/capabilities"),
        [{"type": "http.request", "body": b"", "more_body": True}] * 3,
    )
    assert sent[0]["status"] == 413
    assert calls == []


@pytest.mark.asyncio
async def test_accepted_body_replays_all_bytes_without_changing_them(monkeypatch):
    monkeypatch.setattr(limits, "_MAX_BODY_BYTES", 4)
    calls = []
    middleware = limits.WorkbookRequestLimitMiddleware(app_for(calls))
    sent = await invoke(
        middleware,
        scope("/api/app-workspaces/capabilities"),
        [
            {"type": "http.request", "body": b"12", "more_body": True},
            {"type": "http.request", "body": b"34", "more_body": False},
        ],
    )
    assert sent[0]["status"] == 200
    assert calls == [b"1234"]


@pytest.mark.asyncio
async def test_upload_routes_keep_their_existing_streaming_path(monkeypatch):
    monkeypatch.setattr(limits, "_MAX_BODY_BYTES", 4)
    calls = []
    middleware = limits.WorkbookRequestLimitMiddleware(app_for(calls))
    sent = await invoke(
        middleware,
        scope("/api/projects/project/files/upload/sessions/id/chunks"),
        [
            {"type": "http.request", "body": b"12345", "more_body": False},
        ],
    )
    assert sent[0]["status"] == 200
    assert calls == [b"12345"]


@pytest.mark.asyncio
async def test_other_methods_are_left_to_the_route(monkeypatch):
    monkeypatch.setattr(limits, "_MAX_BODY_BYTES", 4)
    calls = []
    sent = await invoke(
        limits.WorkbookRequestLimitMiddleware(app_for(calls)),
        scope("/api/app-workspaces/capabilities", method="GET"),
        [{"type": "http.request", "body": b"12345", "more_body": False}],
    )
    assert sent[0]["status"] == 200
    assert calls == [b"12345"]


@pytest.mark.asyncio
async def test_busy_limit_does_not_enter_app_and_slot_is_returned(monkeypatch):
    monkeypatch.setattr(limits, "_ADMISSION_SECONDS", 0.01)
    calls = []
    middleware = limits.WorkbookRequestLimitMiddleware(app_for(calls))
    for _ in range(limits._MAX_CONCURRENT_REQUESTS):
        await middleware._slots.acquire()
    sent = await invoke(middleware, scope("/api/app-workspaces/capabilities"), [])
    assert sent[0]["status"] == 503
    assert calls == []
    for _ in range(limits._MAX_CONCURRENT_REQUESTS):
        middleware._slots.release()
    sent = await invoke(
        middleware,
        scope("/api/app-workspaces/capabilities"),
        [
            {"type": "http.request", "body": b"{}", "more_body": False},
        ],
    )
    assert sent[0]["status"] == 200


@pytest.mark.asyncio
async def test_cancellation_while_waiting_does_not_consume_a_slot():
    calls = []
    middleware = limits.WorkbookRequestLimitMiddleware(app_for(calls))
    for _ in range(limits._MAX_CONCURRENT_REQUESTS):
        await middleware._slots.acquire()
    task = asyncio.create_task(invoke(middleware, scope("/api/app-workspaces/capabilities"), []))
    await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    for _ in range(limits._MAX_CONCURRENT_REQUESTS):
        middleware._slots.release()
    assert middleware._slots._value == limits._MAX_CONCURRENT_REQUESTS
    assert calls == []


@pytest.mark.asyncio
async def test_admission_wait_has_a_deadline(monkeypatch):
    monkeypatch.setattr(limits, "_ADMISSION_SECONDS", 0.01)
    calls = []
    middleware = limits.WorkbookRequestLimitMiddleware(app_for(calls))
    for _ in range(limits._MAX_CONCURRENT_REQUESTS):
        await middleware._slots.acquire()

    async def release_later():
        await asyncio.sleep(0.1)
        middleware._slots.release()

    rescue = asyncio.create_task(release_later())
    try:
        sent = await invoke(
            middleware,
            scope("/api/app-workspaces/capabilities"),
            [
                {"type": "http.request", "body": b"{}", "more_body": False},
            ],
        )
    finally:
        rescue.cancel()
        with suppress(asyncio.CancelledError):
            await rescue
    assert sent[0]["status"] == 503
    assert calls == []


@pytest.mark.asyncio
async def test_slow_body_times_out_and_returns_the_slot(monkeypatch):
    monkeypatch.setattr(limits, "_BODY_SECONDS", 0.01)
    calls = []
    middleware = limits.WorkbookRequestLimitMiddleware(app_for(calls))
    sent = []

    async def receive():
        await asyncio.sleep(0.1)
        return {"type": "http.request", "body": b"{}", "more_body": False}

    async def send(message):
        sent.append(message)

    await middleware(scope("/api/app-workspaces/capabilities"), receive, send)
    assert sent[0]["status"] == 408
    assert calls == []
    assert middleware._slots._value == limits._MAX_CONCURRENT_REQUESTS


@pytest.mark.asyncio
async def test_cancellation_during_body_read_releases_the_slot():
    calls = []
    entered = asyncio.Event()
    middleware = limits.WorkbookRequestLimitMiddleware(app_for(calls))

    async def receive():
        entered.set()
        await asyncio.Event().wait()

    async def send(_message):
        pass

    task = asyncio.create_task(middleware(scope("/api/app-workspaces/capabilities"), receive, send))
    await entered.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert middleware._slots._value == limits._MAX_CONCURRENT_REQUESTS
    assert calls == []


@pytest.mark.asyncio
async def test_client_disconnect_during_body_read_releases_the_slot():
    calls = []
    middleware = limits.WorkbookRequestLimitMiddleware(app_for(calls))
    sent = await invoke(
        middleware,
        scope("/api/app-workspaces/capabilities"),
        [
            {"type": "http.request", "body": b"{", "more_body": True},
            {"type": "http.disconnect"},
        ],
    )
    assert sent == []
    assert calls == []
    assert middleware._slots._value == limits._MAX_CONCURRENT_REQUESTS


@pytest.mark.asyncio
async def test_enormous_content_length_is_refused_without_integer_conversion():
    calls = []
    sent = await invoke(
        limits.WorkbookRequestLimitMiddleware(app_for(calls)),
        scope("/api/app-workspaces/capabilities", headers=[(b"content-length", b"9" * 5000)]),
        [],
    )
    assert sent[0]["status"] == 413
    assert calls == []


@pytest.mark.parametrize(
    "headers",
    [
        [(b"content-length", b"no")],
        [(b"content-length", b"1"), (b"content-length", b"1")],
    ],
)
@pytest.mark.asyncio
async def test_invalid_content_length_is_rejected(headers):
    calls = []
    sent = await invoke(
        limits.WorkbookRequestLimitMiddleware(app_for(calls)),
        scope("/api/app-workspaces/capabilities", headers=headers),
        [],
    )
    assert sent[0]["status"] == 400
    assert calls == []


def test_production_installs_guard_before_routes_parse_bodies():
    from fastapi.middleware.cors import CORSMiddleware

    from backend.core.middleware.resource_metering import ResourceMeteringMiddleware
    from backend.main import app

    stack = [item.cls for item in app.user_middleware]
    assert stack.index(CORSMiddleware) < stack.index(limits.WorkbookRequestLimitMiddleware)
    assert stack.index(limits.WorkbookRequestLimitMiddleware) < stack.index(
        ResourceMeteringMiddleware
    )


def test_production_app_rejects_a_large_body_before_parsing():
    from fastapi.testclient import TestClient

    from backend.config import settings
    from backend.main import app

    origin = settings.cors_origins[0]
    response = TestClient(app).post(
        "/api/app-workspaces/capabilities",
        content=b"x" * (limits._MAX_BODY_BYTES + 1),
        headers={"content-type": "application/json", "origin": origin},
    )
    assert response.status_code == 413
    assert response.headers["access-control-allow-origin"] == origin
