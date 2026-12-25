"""Request-scoped realtime origin regression tests."""

from __future__ import annotations

import pytest
from starlette.requests import Request

from backend.api.realtime.origin import RealtimeOriginError, browser_realtime_url
from backend.config import settings


def _request(
    *,
    scheme: str = "https",
    host: str = "lodgeplatform.com",
    forwarded_host: str | None = None,
    forwarded_proto: str | None = None,
    origin: str | None = None,
) -> Request:
    headers = [(b"host", host.encode())]
    if origin is not None:
        headers.append((b"origin", origin.encode()))
    if forwarded_host is not None:
        headers.append((b"x-forwarded-host", forwarded_host.encode()))
    if forwarded_proto is not None:
        headers.append((b"x-forwarded-proto", forwarded_proto.encode()))
    return Request(
        {
            "type": "http",
            "method": "POST",
            "scheme": scheme,
            "path": "/api/realtime/sessions",
            "raw_path": b"/api/realtime/sessions",
            "query_string": b"",
            "headers": headers,
            "server": (host.split(":", 1)[0], 443 if scheme == "https" else 80),
            "client": ("127.0.0.1", 50000),
        }
    )


def test_explicit_realtime_origin_is_preserved(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        settings,
        "realtime_hocuspocus_ws_url",
        "wss://collab.example.com/socket",
    )

    assert browser_realtime_url(_request()) == "wss://collab.example.com/socket"


def test_same_origin_tracks_each_https_request_host(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "realtime_hocuspocus_ws_url", "same-origin")
    monkeypatch.setattr(settings, "trust_proxy_headers", False)

    assert browser_realtime_url(_request(host="lodgeplatform.com")) == (
        "wss://lodgeplatform.com/realtime-collab"
    )
    assert browser_realtime_url(_request(host="schools.example.edu")) == (
        "wss://schools.example.edu/realtime-collab"
    )


def test_same_origin_uses_plain_ws_for_local_http(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "realtime_hocuspocus_ws_url", "same-origin")
    monkeypatch.setattr(settings, "trust_proxy_headers", False)

    assert browser_realtime_url(_request(scheme="http", host="127.0.0.1:5173")) == (
        "ws://127.0.0.1:5173/realtime-collab"
    )


@pytest.mark.parametrize(
    ("origin", "scheme"),
    [("https://lodge.example.com", "wss"), ("https://other.example.com", "ws")],
)
def test_https_page_behind_an_untrusted_proxy_gets_a_secure_socket(
    monkeypatch: pytest.MonkeyPatch, origin: str, scheme: str
) -> None:
    monkeypatch.setattr(settings, "realtime_hocuspocus_ws_url", "same-origin")
    monkeypatch.setattr(settings, "trust_proxy_headers", False)

    request = _request(scheme="http", host="lodge.example.com", origin=origin)
    assert browser_realtime_url(request) == f"{scheme}://lodge.example.com/realtime-collab"


def test_forwarded_origin_requires_explicit_proxy_trust(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "realtime_hocuspocus_ws_url", "same-origin")
    request = _request(
        scheme="http",
        host="api:8000",
        forwarded_host="schools.example.edu",
        forwarded_proto="https",
    )

    monkeypatch.setattr(settings, "trust_proxy_headers", False)
    assert browser_realtime_url(request) == "ws://api:8000/realtime-collab"

    monkeypatch.setattr(settings, "trust_proxy_headers", True)
    assert browser_realtime_url(request) == "wss://schools.example.edu/realtime-collab"


@pytest.mark.parametrize(
    ("forwarded_host", "forwarded_proto"),
    [
        ("victim.example, attacker.example", "https"),
        ("user@attacker.example", "https"),
        ("attacker.example/path", "https"),
        ("attacker.example", "javascript"),
    ],
)
def test_malformed_forwarded_origins_fail_closed(
    monkeypatch: pytest.MonkeyPatch,
    forwarded_host: str,
    forwarded_proto: str,
) -> None:
    monkeypatch.setattr(settings, "realtime_hocuspocus_ws_url", "same-origin")
    monkeypatch.setattr(settings, "trust_proxy_headers", True)

    with pytest.raises(RealtimeOriginError):
        browser_realtime_url(
            _request(
                forwarded_host=forwarded_host,
                forwarded_proto=forwarded_proto,
            )
        )
