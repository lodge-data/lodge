from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from backend.app_ide_runtime.gateway import COOKIE_NAME, AppIdeGateway, create_app
from backend.app_ide_runtime.protocol import csp_with_parent

ORIGIN_HEADERS = {"origin": "http://testserver"}


@pytest.mark.parametrize(
    "missing_name",
    ["LODGE_APP_IDE_PUBLIC_ORIGIN", "LODGE_APP_IDE_PARENT_ORIGIN"],
)
def test_gateway_factory_requires_both_browser_origins(monkeypatch, missing_name: str) -> None:
    monkeypatch.setenv("LODGE_APP_IDE_PUBLIC_ORIGIN", "https://ide.lodge.example")
    monkeypatch.setenv("LODGE_APP_IDE_PARENT_ORIGIN", "https://lodge.example")
    monkeypatch.delenv(missing_name)

    with pytest.raises(RuntimeError, match="both values are required"):
        create_app()


def test_fragment_exchange_is_one_time_and_issues_scoped_httponly_cookie(
    runtime_manager,
    api_session,
) -> None:
    grant = api_session()
    client = TestClient(AppIdeGateway(runtime_manager, secure_cookies=False))

    bootstrap = client.get(f"/sessions/{grant.session_id}/")
    assert bootstrap.status_code == 200
    assert grant.fragment_token not in bootstrap.text
    assert "location.hash" in bootstrap.text
    csp = bootstrap.headers["content-security-policy"]
    assert "script-src 'nonce-" in csp
    assert "unsafe-inline" not in csp
    nonce = csp.split("script-src 'nonce-", 1)[1].split("'", 1)[0]
    assert f'<script nonce="{nonce}">' in bootstrap.text

    exchange = client.post(
        f"/sessions/{grant.session_id}/exchange",
        json={"exchange_token": grant.fragment_token},
        headers=ORIGIN_HEADERS,
    )
    assert exchange.status_code == 204
    cookie = exchange.headers["set-cookie"]
    assert cookie.startswith(f"{COOKIE_NAME}=")
    assert f"Path=/sessions/{grant.session_id}/" in cookie
    assert "HttpOnly" in cookie
    assert "SameSite=Strict" in cookie
    assert grant.fragment_token not in cookie

    replay = TestClient(AppIdeGateway(runtime_manager, secure_cookies=False)).post(
        f"/sessions/{grant.session_id}/exchange",
        json={"exchange_token": grant.fragment_token},
        headers=ORIGIN_HEADERS,
    )
    assert replay.status_code == 401

    redirect = client.get(f"/sessions/{grant.session_id}/", follow_redirects=False)
    assert redirect.status_code == 303
    assert redirect.headers["location"] == (
        f"/sessions/{grant.session_id}/ide/?folder=%2Fworkspace"
    )
    assert redirect.headers["cache-control"] == "no-store"


def test_bootstrap_allows_exact_configured_lodge_parent(runtime_manager, api_session) -> None:
    grant = api_session()
    client = TestClient(AppIdeGateway(runtime_manager, parent_origin="https://lodge.example"))

    response = client.get(f"/sessions/{grant.session_id}/")

    assert response.status_code == 200
    assert "frame-ancestors https://lodge.example" in response.headers["content-security-policy"]


def test_gateway_shutdown_suspends_without_deleting_workspace(
    runtime_manager, api_session, monkeypatch
) -> None:
    class LiveProcess:
        pid = 123
        status: int | None = None

        def poll(self) -> int | None:
            return self.status

        def wait(self, *, timeout: int) -> int:
            del timeout
            self.status = 0
            return 0

    grant = api_session()
    runtime_manager.ensure_started(grant.session_id)
    session_root = runtime_manager.store.session_dir(grant.session_id)
    source = session_root / "workspace" / "src" / "main.tsx"
    source.write_text("const deploySafe = true;", encoding="utf-8")
    runtime_manager._processes[grant.session_id] = LiveProcess()  # type: ignore[assignment]
    monkeypatch.setattr("backend.app_ide_runtime.manager.os.killpg", lambda *_args: None)

    with TestClient(AppIdeGateway(runtime_manager)):
        pass

    assert source.read_text(encoding="utf-8") == "const deploySafe = true;"
    manifest = runtime_manager.store.load(grant.session_id)
    assert manifest is not None and manifest.active and manifest.process_id is None
    assert runtime_manager.ensure_started(grant.session_id).active


def test_cookie_is_bound_to_one_session(runtime_manager, api_session) -> None:
    first = api_session()
    second = api_session()
    client = TestClient(AppIdeGateway(runtime_manager, secure_cookies=False))
    assert (
        client.post(
            f"/sessions/{first.session_id}/exchange",
            json={"exchange_token": first.fragment_token},
            headers=ORIGIN_HEADERS,
        ).status_code
        == 204
    )

    # Supplying session A's cookie explicitly against B cannot authorize it.
    cookie_value = client.cookies.get(COOKIE_NAME)
    response = client.get(
        f"/sessions/{second.session_id}/ide/",
        headers={"cookie": f"{COOKIE_NAME}={cookie_value}"},
    )
    assert response.status_code == 401


def test_expired_or_revoked_session_fails_closed(runtime_manager, api_session) -> None:
    now = datetime.now(timezone.utc)
    grant = api_session(
        ttl=timedelta(seconds=1),
        now=now - timedelta(minutes=1),
    )
    client = TestClient(AppIdeGateway(runtime_manager, secure_cookies=False))
    assert (
        client.post(
            f"/sessions/{grant.session_id}/exchange",
            json={"exchange_token": grant.fragment_token},
            headers=ORIGIN_HEADERS,
        ).status_code
        == 404
    )

    revoked = api_session()
    runtime_manager.store.revoke(revoked.session_id)
    assert (
        client.post(
            f"/sessions/{revoked.session_id}/exchange",
            json={"exchange_token": revoked.fragment_token},
            headers=ORIGIN_HEADERS,
        ).status_code
        == 404
    )


def test_transient_start_failure_does_not_consume_exchange_token(
    runtime_manager, api_session, monkeypatch
) -> None:
    grant = api_session()
    start = runtime_manager.ensure_started
    attempts = 0

    def flaky_start(session_id: str):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise RuntimeError("capacity temporarily unavailable")
        return start(session_id)

    monkeypatch.setattr(runtime_manager, "ensure_started", flaky_start)
    client = TestClient(AppIdeGateway(runtime_manager, secure_cookies=False))
    request = {
        "json": {"exchange_token": grant.fragment_token},
        "headers": ORIGIN_HEADERS,
    }

    assert client.post(f"/sessions/{grant.session_id}/exchange", **request).status_code == 503
    retry = client.post(f"/sessions/{grant.session_id}/exchange", **request)

    assert retry.status_code == 204
    manifest = runtime_manager.store.load(grant.session_id)
    assert manifest is not None and manifest.active and manifest.exchange_consumed


def test_invalid_exchange_token_never_starts_runtime(
    runtime_manager, api_session, monkeypatch
) -> None:
    grant = api_session()
    started = False

    def record_start(_session_id: str):
        nonlocal started
        started = True
        raise AssertionError("invalid credentials must not start a runtime")

    monkeypatch.setattr(runtime_manager, "ensure_started", record_start)
    client = TestClient(AppIdeGateway(runtime_manager, secure_cookies=False))

    response = client.post(
        f"/sessions/{grant.session_id}/exchange",
        json={"exchange_token": "not-the-session-token"},
        headers=ORIGIN_HEADERS,
    )

    assert response.status_code == 401
    assert not started


def test_established_websocket_closes_when_authorization_is_revoked(
    runtime_manager, api_session, monkeypatch
) -> None:
    from backend.app_ide_runtime.websocket_auth import wait_until_unauthorized

    class FakeUpstream:
        subprotocol = None

        async def send(self, _message) -> None:
            return None

        async def close(self) -> None:
            return None

        def __aiter__(self):
            return self

        async def __anext__(self):
            await asyncio.Event().wait()
            raise StopAsyncIteration

    class FakeConnection:
        async def __aenter__(self):
            return FakeUpstream()

        async def __aexit__(self, *_args) -> None:
            return None

    async def fast_authorization_watch(store, session_id: str, cookie_token: str):
        await wait_until_unauthorized(
            store,
            session_id,
            cookie_token,
            interval_seconds=0.01,
        )

    monkeypatch.setattr(
        "websockets.asyncio.client.unix_connect", lambda *_args, **_kwargs: FakeConnection()
    )
    monkeypatch.setattr(
        "backend.app_ide_runtime.gateway.wait_until_unauthorized",
        fast_authorization_watch,
    )
    grant = api_session()
    client = TestClient(AppIdeGateway(runtime_manager, secure_cookies=False))
    assert (
        client.post(
            f"/sessions/{grant.session_id}/exchange",
            json={"exchange_token": grant.fragment_token},
            headers=ORIGIN_HEADERS,
        ).status_code
        == 204
    )

    with pytest.raises(WebSocketDisconnect) as closed:
        with client.websocket_connect(
            f"/sessions/{grant.session_id}/ide/websocket",
            headers=ORIGIN_HEADERS,
        ) as websocket:
            runtime_manager.store.revoke(grant.session_id)
            websocket.receive_text()

    assert closed.value.code == 4401


def test_cross_origin_exchange_is_rejected(runtime_manager, api_session) -> None:
    grant = api_session()
    client = TestClient(AppIdeGateway(runtime_manager, expected_origin="https://ide.lodge.test"))
    response = client.post(
        f"/sessions/{grant.session_id}/exchange",
        json={"exchange_token": grant.fragment_token},
        headers={"host": "ide.lodge.test", "origin": "https://attacker.invalid"},
    )
    assert response.status_code == 403


def test_configured_ide_host_is_enforced(runtime_manager, api_session) -> None:
    grant = api_session()
    client = TestClient(AppIdeGateway(runtime_manager, expected_origin="https://ide.lodge.test"))

    response = client.get(
        f"/sessions/{grant.session_id}/",
        headers={"host": "attacker.invalid"},
    )

    assert response.status_code == 404


def test_proxy_preserves_full_session_base_path(
    runtime_manager,
    api_session,
) -> None:
    grant = api_session()
    gateway = AppIdeGateway(runtime_manager, secure_cookies=False)
    client = TestClient(gateway)
    assert (
        client.post(
            f"/sessions/{grant.session_id}/exchange",
            json={"exchange_token": grant.fragment_token},
            headers=ORIGIN_HEADERS,
        ).status_code
        == 204
    )
    captured = {}

    async def fake_proxy(scope, receive, send, socket_path, session_id, path, frame_parent):
        captured["path"] = path
        await gateway._json(send, 200, {"ok": True})

    gateway._proxy_http = fake_proxy
    response = client.get(f"/sessions/{grant.session_id}/ide/static/out.js")
    assert response.status_code == 200
    assert captured["path"] == f"/sessions/{grant.session_id}/ide/static/out.js"


def test_exchange_requires_browser_origin(runtime_manager, api_session) -> None:
    grant = api_session()
    client = TestClient(AppIdeGateway(runtime_manager, secure_cookies=False))
    response = client.post(
        f"/sessions/{grant.session_id}/exchange",
        json={"exchange_token": grant.fragment_token},
    )
    assert response.status_code == 403


def test_proxy_csp_allows_lodge_and_the_nested_extension_host() -> None:
    csp = csp_with_parent(
        b"default-src 'self'; frame-ancestors 'self'; script-src 'self'",
        "https://lodge.example",
    ).decode()
    assert "default-src 'self'" in csp
    assert "script-src 'self'" in csp
    assert "frame-ancestors https://lodge.example 'self'" in csp
    assert csp.count("frame-ancestors") == 1
    assert csp_with_parent(None, None) == b"frame-ancestors 'none'"


def test_openvscode_cookie_is_rewritten_to_the_session_path(runtime_manager) -> None:
    gateway = AppIdeGateway(runtime_manager, secure_cookies=True)
    session_id = "00000000-0000-4000-8000-000000000123"

    rewritten = gateway._rewrite_upstream_cookie(
        session_id,
        b"vscode-tkn=derived-token; Max-Age=604800; SameSite=Lax",
        None,
    )

    assert rewritten == (
        b"vscode-tkn=derived-token; "
        b"Path=/sessions/00000000-0000-4000-8000-000000000123/; SameSite=Strict; Secure"
    )


@pytest.mark.parametrize("partial", [False, True])
def test_disconnected_http_request_stops_without_reply_and_allows_next_request(
    runtime_manager,
    api_session,
    partial,
) -> None:
    grant = api_session()
    gateway = AppIdeGateway(runtime_manager, secure_cookies=False)
    events = []
    reads = 0

    async def receive():
        nonlocal reads
        reads += 1
        if partial and reads == 1:
            return {"type": "http.request", "body": b"{", "more_body": True}
        assert reads == (2 if partial else 1), "Gateway read again after the client disconnected"
        return {"type": "http.disconnect"}

    async def send(message):
        events.append(message)

    asyncio.run(
        gateway(
            {
                "type": "http",
                "method": "POST",
                "scheme": "http",
                "path": f"/sessions/{grant.session_id}/exchange",
                "headers": [(b"host", b"testserver"), (b"origin", b"http://testserver")],
            },
            receive,
            send,
        )
    )
    assert events == []
    assert reads == (2 if partial else 1)
    assert TestClient(gateway).get(f"/sessions/{grant.session_id}/").status_code == 200


@pytest.mark.parametrize(
    "upstream_policy", [None, "default-src 'self'; frame-ancestors https://other.invalid"]
)
def test_proxy_response_permits_the_full_editor_ancestor_chain(
    runtime_manager, api_session, monkeypatch, upstream_policy
) -> None:
    grant = api_session()
    gateway = AppIdeGateway(
        runtime_manager, secure_cookies=False, parent_origin="https://lodge.example"
    )
    client = TestClient(gateway)
    exchanged = client.post(
        f"/sessions/{grant.session_id}/exchange",
        json={"exchange_token": grant.fragment_token},
        headers=ORIGIN_HEADERS,
    )
    assert exchanged.status_code == 204

    def upstream(request):
        headers = {"content-security-policy": upstream_policy} if upstream_policy else {}
        return httpx.Response(
            200, headers=headers, text="<!doctype html><title>Extension host</title>"
        )

    monkeypatch.setattr(
        "backend.app_ide_runtime.gateway.httpx.AsyncHTTPTransport",
        lambda **_: httpx.MockTransport(upstream),
    )
    response = client.get(
        f"/sessions/{grant.session_id}/ide/static/webWorkerExtensionHostIframe.html"
    )
    assert response.status_code == 200
    csp = response.headers["content-security-policy"]
    assert "frame-ancestors https://lodge.example 'self'" in csp
    assert "other.invalid" not in csp and "*" not in csp
    if upstream_policy:
        assert "default-src 'self'" in csp


def test_session_parent_origin_replaces_the_configured_parent(runtime_manager, api_session) -> None:
    # The API records a verified tenant custom domain for a session opened
    # there; only that session may be framed by it.
    custom = api_session(metadata={"parent_origin": "https://app.acme.example"})
    plain = api_session()
    client = TestClient(AppIdeGateway(runtime_manager, parent_origin="https://lodge.example"))

    framed_by_custom = client.get(f"/sessions/{custom.session_id}/")
    csp = framed_by_custom.headers["content-security-policy"]
    assert "frame-ancestors https://app.acme.example" in csp
    assert "lodge.example" not in csp

    framed_by_lodge = client.get(f"/sessions/{plain.session_id}/")
    assert (
        "frame-ancestors https://lodge.example"
        in framed_by_lodge.headers["content-security-policy"]
    )
    assert "acme" not in framed_by_lodge.headers["content-security-policy"]


@pytest.mark.parametrize(
    "recorded", ["https://app.acme.example/path", "javascript:alert(1)", "*", "'self' *"]
)
def test_malformed_session_parent_never_widens_framing(
    runtime_manager, api_session, recorded
) -> None:
    grant = api_session(metadata={"parent_origin": recorded})
    client = TestClient(AppIdeGateway(runtime_manager, parent_origin="https://lodge.example"))

    csp = client.get(f"/sessions/{grant.session_id}/").headers["content-security-policy"]

    assert csp.endswith("frame-ancestors https://lodge.example")
    assert "*" not in csp and "javascript" not in csp


def test_proxied_editor_responses_use_the_session_parent(
    runtime_manager, api_session, monkeypatch
) -> None:
    grant = api_session(metadata={"parent_origin": "https://app.acme.example"})
    gateway = AppIdeGateway(
        runtime_manager, secure_cookies=False, parent_origin="https://lodge.example"
    )
    client = TestClient(gateway)
    exchanged = client.post(
        f"/sessions/{grant.session_id}/exchange",
        json={"exchange_token": grant.fragment_token},
        headers=ORIGIN_HEADERS,
    )
    assert exchanged.status_code == 204
    monkeypatch.setattr(
        "backend.app_ide_runtime.gateway.httpx.AsyncHTTPTransport",
        lambda **_: httpx.MockTransport(lambda _request: httpx.Response(200, text="ok")),
    )

    response = client.get(f"/sessions/{grant.session_id}/ide/static/out.js")

    csp = response.headers["content-security-policy"]
    assert "frame-ancestors https://app.acme.example 'self'" in csp
    assert "lodge.example" not in csp


def test_a_custom_domain_session_gets_partitioned_cross_site_cookies(
    runtime_manager, api_session
) -> None:
    # Framed by a tenant domain, the editor is cross-site to its own origin:
    # its cookies must be SameSite=None, Secure and partitioned to that site.
    custom = api_session(metadata={"parent_origin": "https://app.acme.example"})
    plain = api_session()
    gateway = AppIdeGateway(
        runtime_manager, secure_cookies=True, parent_origin="https://lodge.example"
    )
    client = TestClient(gateway, base_url="https://testserver")

    for grant, expected in (
        (custom, "SameSite=None; Secure; Partitioned"),
        (plain, "SameSite=Strict; Secure"),
    ):
        exchanged = client.post(
            f"/sessions/{grant.session_id}/exchange",
            json={"exchange_token": grant.fragment_token},
            headers={"origin": "https://testserver"},
        )
        assert exchanged.status_code == 204, exchanged.text
        assert exchanged.headers["set-cookie"].endswith(f"HttpOnly; {expected}")

    rewritten = gateway._rewrite_upstream_cookie(
        custom.session_id, b"vscode-tkn=t; SameSite=Lax", "https://app.acme.example"
    )
    assert rewritten is not None and rewritten.endswith(b"SameSite=None; Secure; Partitioned")
