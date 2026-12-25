"""ASGI authentication gateway and Unix-socket proxy for browser IDE sessions."""

from __future__ import annotations

import asyncio
import json
import os
import secrets
from http.cookies import SimpleCookie
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx

from backend.app_ide_runtime.control import RuntimeControlClient
from backend.app_ide_runtime.manifests import SessionManifest
from backend.app_ide_runtime.protocol import (
    COOKIE_NAME,
    HOP_HEADERS,
    RequestDisconnected,
    bootstrap_html,
    cookie,
    csp_with_parent,
    location_without_token,
    normalize_origin,
    proxy_headers,
    query_with_token,
    query_without_token,
    read_request_body,
    session_route,
)
from backend.app_ide_runtime.websocket_auth import wait_until_unauthorized


class AppIdeGateway:
    def __init__(
        self,
        manager: Any,
        *,
        expected_origin: str | None = None,
        parent_origin: str | None = None,
        secure_cookies: bool = True,
    ) -> None:
        self.manager = manager
        self.expected_origin = normalize_origin(expected_origin)
        self.parent_origin = normalize_origin(parent_origin)
        self.secure_cookies = secure_cookies

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] == "lifespan":
            await self._lifespan(receive, send)
        elif scope["type"] == "http":
            try:
                await self._http(scope, receive, send)
            except RequestDisconnected:
                return
        elif scope["type"] == "websocket":
            await self._websocket(scope, receive, send)

    async def _lifespan(self, receive, send) -> None:
        while True:
            message = await receive()
            if message["type"] == "lifespan.startup":
                await send({"type": "lifespan.startup.complete"})
            elif message["type"] == "lifespan.shutdown":
                self.manager.shutdown()
                await send({"type": "lifespan.shutdown.complete"})
                return

    def _origin_allowed(self, scope) -> bool:
        all_headers = scope.get("headers", [])
        origins = [value for name, value in all_headers if name.lower() == b"origin"]
        if not origins:
            return scope["type"] == "http"
        if len(origins) != 1:
            return False
        origin = origins[0].decode("latin-1").rstrip("/")
        if self.expected_origin is not None:
            return origin == self.expected_origin
        hosts = [value for name, value in all_headers if name.lower() == b"host"]
        if len(hosts) != 1:
            return False
        host = hosts[0].decode("latin-1")
        scheme = "https" if scope.get("scheme") in {"https", "wss"} else "http"
        return origin == f"{scheme}://{host}"

    def _frame_parent(self, manifest: SessionManifest) -> str | None:
        """The origin allowed to frame this session's editor.

        The API records a session's own parent only for a verified custom
        domain of the session's tenant; a malformed value never widens the
        policy, it falls back to the configured Lodge parent.
        """
        if manifest.parent_origin is None:
            return self.parent_origin
        try:
            return normalize_origin(manifest.parent_origin) or self.parent_origin
        except ValueError:
            return self.parent_origin

    def _cookie_attributes(self, frame_parent: str | None) -> str:
        """SameSite and Secure attributes for this session's cookies.

        A session framed by the configured Lodge parent is same-site and keeps
        ``SameSite=Strict``. One framed by a tenant custom domain is
        cross-site: its browser sends the cookie inside that frame only as a
        partitioned ``SameSite=None; Secure`` cookie, keyed to the framing
        site, so it never travels anywhere else. Plain-HTTP (loopback) runs
        cannot set such a cookie and keep ``Strict``.
        """
        if frame_parent is not None and frame_parent != self.parent_origin and self.secure_cookies:
            return "SameSite=None; Secure; Partitioned"
        return "SameSite=Strict; Secure" if self.secure_cookies else "SameSite=Strict"

    def _host_allowed(self, scope) -> bool:
        hosts = [
            value.decode("latin-1")
            for name, value in scope.get("headers", [])
            if name.lower() == b"host"
        ]
        if len(hosts) != 1:
            return False
        if self.expected_origin is None:
            return True
        return hosts[0] == urlsplit(self.expected_origin).netloc

    async def _http(self, scope, receive, send) -> None:
        if scope["path"] == "/healthz":
            try:
                healthy = self.manager.health().get("ok") is True
            except (OSError, RuntimeError, ValueError):
                healthy = False
            await self._json(send, 200 if healthy else 503, {"ok": healthy})
            return
        route = session_route(scope["path"])
        if route is None or not self._host_allowed(scope):
            await self._json(send, 404, {"detail": "not found"})
            return
        session_id, suffix = route
        try:
            session_id = self.manager.normalize_session_id(session_id)
        except ValueError:
            await self._json(send, 404, {"detail": "session not found"})
            return
        manifest = self.manager.store.load(session_id)
        if manifest is None or not manifest.active:
            await self._json(send, 404, {"detail": "session not found"})
            return
        cookie_token = cookie(scope["headers"])
        authorized = self.manager.store.authorize_cookie(session_id, cookie_token)
        if suffix == "/" and scope["method"] == "GET" and authorized:
            await self._redirect(send, f"/sessions/{session_id}/ide/?folder=%2Fworkspace")
            return
        if suffix == "/" and scope["method"] == "GET" and not authorized:
            nonce = secrets.token_urlsafe(24)
            ancestor = self._frame_parent(manifest) or "'none'"
            content_security_policy = (
                "default-src 'none'; "
                f"script-src 'nonce-{nonce}'; "
                "connect-src 'self'; base-uri 'none'; form-action 'none'; "
                f"frame-ancestors {ancestor}"
            ).encode("ascii")
            await self._response(
                send,
                200,
                bootstrap_html(session_id, nonce),
                b"text/html; charset=utf-8",
                extra_headers=[
                    (b"content-security-policy", content_security_policy),
                    (b"referrer-policy", b"no-referrer"),
                    (b"x-content-type-options", b"nosniff"),
                ],
            )
            return
        if suffix == "/exchange" and scope["method"] == "POST":
            has_origin = any(name.lower() == b"origin" for name, _value in scope["headers"])
            if not has_origin or not self._origin_allowed(scope):
                await self._json(send, 403, {"detail": "invalid origin"})
                return
            try:
                body = await read_request_body(receive, 4096)
            except ValueError:
                await self._json(send, 413, {"detail": "request body too large"})
                return
            try:
                token = json.loads(body).get("exchange_token")
            except (json.JSONDecodeError, AttributeError):
                token = None
            if not isinstance(token, str):
                await self._json(send, 400, {"detail": "invalid exchange token"})
                return
            if not self.manager.store.validate_exchange(session_id, token):
                await self._json(send, 401, {"detail": "invalid exchange token"})
                return
            issued = secrets.token_urlsafe(32)
            try:
                await asyncio.to_thread(self.manager.ensure_started, session_id)
            except (OSError, RuntimeError, ValueError):
                await self._json(send, 503, {"detail": "editor runtime unavailable"})
                return
            if not self.manager.store.exchange(session_id, token, issued):
                await self._json(send, 401, {"detail": "invalid exchange token"})
                return
            attributes = self._cookie_attributes(self._frame_parent(manifest))
            set_cookie = (
                f"{COOKIE_NAME}={issued}; Path=/sessions/{session_id}/; HttpOnly; {attributes}"
            ).encode("latin-1")
            await self._json(send, 204, None, extra_headers=[(b"set-cookie", set_cookie)])
            return
        if not authorized:
            await self._json(send, 401, {"detail": "session authorization required"})
            return
        if not suffix.startswith("/ide"):
            await self._json(send, 404, {"detail": "not found"})
            return
        has_origin = any(name.lower() == b"origin" for name, _value in scope["headers"])
        if has_origin and not self._origin_allowed(scope):
            await self._json(send, 403, {"detail": "invalid origin"})
            return
        try:
            manifest = await asyncio.to_thread(self.manager.ensure_started, session_id)
        except (OSError, RuntimeError, ValueError):
            await self._json(send, 503, {"detail": "editor runtime unavailable"})
            return
        await self._proxy_http(
            scope,
            receive,
            send,
            manifest.socket_path,
            session_id,
            scope["path"],
            self._frame_parent(manifest),
        )

    async def _proxy_http(
        self,
        scope,
        receive,
        send,
        socket_path: str,
        session_id: str,
        path: str,
        frame_parent: str | None,
    ) -> None:
        try:
            body = await read_request_body(receive, 64 * 1024 * 1024)
        except ValueError:
            await self._json(send, 413, {"detail": "request body too large"})
            return
        token = (
            self.manager.store.session_dir(session_id) / "runtime" / "connection-token"
        ).read_text()
        query = (
            query_without_token(scope.get("query_string", b""))
            if secrets.compare_digest(
                self._named_cookie(scope["headers"], "vscode-tkn") or "",
                token,
            )
            else query_with_token(scope.get("query_string", b""), token)
        )
        upstream_headers = proxy_headers(scope["headers"])
        external_host = next(value for name, value in scope["headers"] if name.lower() == b"host")
        upstream_headers = [
            (name, external_host if name.lower() == b"host" else value)
            for name, value in upstream_headers
        ]
        upstream_headers.append((b"cookie", f"vscode-tkn={token}".encode("latin-1")))
        transport = httpx.AsyncHTTPTransport(uds=socket_path)
        try:
            async with httpx.AsyncClient(transport=transport, timeout=60.0) as client:
                response = await client.request(
                    scope["method"],
                    f"http://localhost{path}?{query}",
                    headers=upstream_headers,
                    content=body,
                )
        except (httpx.HTTPError, OSError):
            await self._json(send, 502, {"detail": "editor runtime unavailable"})
            return
        headers = []
        saw_csp = False
        for name, value in response.headers.raw:
            if name.lower() in HOP_HEADERS:
                continue
            if name.lower() == b"x-frame-options":
                continue
            if name.lower() == b"set-cookie":
                rewritten = self._rewrite_upstream_cookie(session_id, value, frame_parent)
                if rewritten is None:
                    continue
                value = rewritten
            if name.lower() == b"location":
                value = location_without_token(value)
            if name.lower() == b"content-security-policy":
                value = csp_with_parent(value, frame_parent)
                saw_csp = True
            headers.append((name, value))
        if not saw_csp:
            headers.append((b"content-security-policy", csp_with_parent(None, frame_parent)))
        await send(
            {"type": "http.response.start", "status": response.status_code, "headers": headers}
        )
        await send({"type": "http.response.body", "body": response.content})

    async def _websocket(self, scope, receive, send) -> None:
        route = session_route(scope["path"])
        if route is None or not self._host_allowed(scope) or not self._origin_allowed(scope):
            await send({"type": "websocket.close", "code": 4403})
            return
        session_id, suffix = route
        try:
            session_id = self.manager.normalize_session_id(session_id)
        except ValueError:
            await send({"type": "websocket.close", "code": 4404})
            return
        cookie_token = cookie(scope["headers"])
        manifest = self.manager.store.load(session_id)
        if (
            manifest is None
            or not manifest.active
            or not suffix.startswith("/ide")
            or cookie_token is None
            or not self.manager.store.authorize_cookie(session_id, cookie_token)
        ):
            await send({"type": "websocket.close", "code": 4401})
            return
        try:
            manifest = await asyncio.to_thread(self.manager.ensure_started, session_id)
        except (OSError, RuntimeError, ValueError):
            await send({"type": "websocket.close", "code": 1011})
            return
        from websockets.asyncio.client import unix_connect
        from websockets.exceptions import WebSocketException

        token = (
            self.manager.store.session_dir(session_id) / "runtime" / "connection-token"
        ).read_text()
        query = query_without_token(scope.get("query_string", b""))
        external_host = next(
            value.decode("latin-1") for name, value in scope["headers"] if name.lower() == b"host"
        )
        uri = f"ws://{external_host}{scope['path']}?{query}"
        headers = [
            (name.decode("latin-1"), value.decode("latin-1"))
            for name, value in proxy_headers(scope["headers"], internal_origin=False)
            if name.lower() != b"host"
        ]
        headers.append(("cookie", f"vscode-tkn={token}"))
        try:
            async with unix_connect(
                manifest.socket_path,
                uri=uri,
                additional_headers=headers,
                origin="http://localhost",
                subprotocols=scope.get("subprotocols") or None,
            ) as upstream:
                await send({"type": "websocket.accept", "subprotocol": upstream.subprotocol})
                tasks = {
                    asyncio.create_task(self._client_to_upstream(receive, upstream)),
                    asyncio.create_task(self._upstream_to_client(send, upstream)),
                }
                authorization = asyncio.create_task(
                    wait_until_unauthorized(self.manager.store, session_id, cookie_token)
                )
                tasks.add(authorization)
                done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                for task in pending:
                    task.cancel()
                await asyncio.gather(*pending, return_exceptions=True)
                if authorization in done:
                    await upstream.close()
                    await send({"type": "websocket.close", "code": 4401})
                    return
                for task in done:
                    task.result()
        except (OSError, TimeoutError, WebSocketException):
            await send({"type": "websocket.close", "code": 1011})

    @staticmethod
    def _named_cookie(headers: list[tuple[bytes, bytes]], name: str) -> str | None:
        jar = SimpleCookie()
        for header_name, value in headers:
            if header_name.lower() != b"cookie":
                continue
            try:
                jar.load(value.decode("latin-1"))
            except ValueError:
                return None
        morsel = jar.get(name)
        return morsel.value if morsel is not None else None

    def _rewrite_upstream_cookie(
        self, session_id: str, value: bytes, frame_parent: str | None
    ) -> bytes | None:
        jar = SimpleCookie()
        try:
            jar.load(value.decode("latin-1"))
        except ValueError:
            return None
        morsel = jar.get("vscode-tkn")
        if morsel is None:
            return None
        attributes = self._cookie_attributes(frame_parent)
        return (f"vscode-tkn={morsel.value}; Path=/sessions/{session_id}/; {attributes}").encode(
            "latin-1"
        )

    @staticmethod
    async def _client_to_upstream(receive, upstream) -> None:
        while True:
            message = await receive()
            if message["type"] == "websocket.disconnect":
                await upstream.close()
                return
            if message["type"] == "websocket.receive":
                await upstream.send(
                    message.get("bytes")
                    if message.get("bytes") is not None
                    else message.get("text", "")
                )

    @staticmethod
    async def _upstream_to_client(send, upstream) -> None:
        async for message in upstream:
            key = "text" if isinstance(message, str) else "bytes"
            await send({"type": "websocket.send", key: message})

    @staticmethod
    async def _response(
        send,
        status: int,
        body: bytes,
        content_type: bytes,
        *,
        extra_headers: list[tuple[bytes, bytes]] | None = None,
    ) -> None:
        headers = [
            (b"content-type", content_type),
            (b"cache-control", b"no-store"),
            (b"content-length", str(len(body)).encode()),
        ]
        headers.extend(extra_headers or [])
        await send({"type": "http.response.start", "status": status, "headers": headers})
        await send({"type": "http.response.body", "body": body})

    @staticmethod
    async def _redirect(send, location: str) -> None:
        await send(
            {
                "type": "http.response.start",
                "status": 303,
                "headers": [
                    (b"location", location.encode("ascii")),
                    (b"cache-control", b"no-store"),
                    (b"content-length", b"0"),
                ],
            }
        )
        await send({"type": "http.response.body", "body": b""})

    @staticmethod
    async def _json(send, status: int, payload, *, extra_headers=None) -> None:
        body = b"" if payload is None else json.dumps(payload, separators=(",", ":")).encode()
        headers = [
            (b"content-type", b"application/json"),
            (b"cache-control", b"no-store"),
            (b"content-length", str(len(body)).encode()),
        ]
        headers.extend(extra_headers or [])
        await send({"type": "http.response.start", "status": status, "headers": headers})
        await send({"type": "http.response.body", "body": body})


def create_app() -> AppIdeGateway:
    """Uvicorn factory using only runtime-specific, non-secret settings."""
    shared_root = Path(os.environ.get("LODGE_APP_IDE_SHARED_ROOT", "/app-ide-sessions"))
    public_origin = os.environ.get("LODGE_APP_IDE_PUBLIC_ORIGIN", "").strip()
    parent_origin = os.environ.get("LODGE_APP_IDE_PARENT_ORIGIN", "").strip()
    if not public_origin or not parent_origin:
        raise RuntimeError(
            "LODGE_APP_IDE_PUBLIC_ORIGIN and LODGE_APP_IDE_PARENT_ORIGIN: both values are required"
        )
    parsed_origin = urlsplit(public_origin)
    if (
        parsed_origin.scheme not in {"http", "https"}
        or not parsed_origin.netloc
        or parsed_origin.username is not None
        or parsed_origin.password is not None
        or parsed_origin.query
        or parsed_origin.fragment
        or (
            parsed_origin.scheme == "http"
            and parsed_origin.hostname not in {"localhost", "127.0.0.1", "::1"}
        )
    ):
        raise RuntimeError("LODGE_APP_IDE_PUBLIC_ORIGIN must use HTTPS outside loopback")
    try:
        normalized_parent_origin = normalize_origin(parent_origin)
    except ValueError as exc:
        raise RuntimeError(
            "LODGE_APP_IDE_PARENT_ORIGIN must be an absolute HTTP(S) origin"
        ) from exc
    if normalized_parent_origin is None:
        raise RuntimeError("LODGE_APP_IDE_PARENT_ORIGIN is required")

    manager = RuntimeControlClient(
        state_root=shared_root,
        socket_path=shared_root / ".runtime-control.sock",
    )
    return AppIdeGateway(
        manager,
        expected_origin=f"{parsed_origin.scheme}://{parsed_origin.netloc}",
        parent_origin=normalized_parent_origin,
        secure_cookies=parsed_origin.scheme == "https",
    )


__all__ = ["AppIdeGateway", "COOKIE_NAME", "create_app"]
