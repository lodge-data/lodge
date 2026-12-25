"""An app's outbound request is shaped here before policy ever sees it.

Every field arrives from code the agent wrote and the app runs, so the
interesting cases are the malformed and the hostile ones, not the happy path.
"""

from __future__ import annotations

import json
import threading
import uuid
from http.server import BaseHTTPRequestHandler, HTTPServer

import lodge_egress
import pytest
from lodge_egress import _guard

from backend.core.sandbox import egress
from backend.modules.app_workspaces import outbound_fetch
from backend.modules.app_workspaces.outbound_fetch import (
    MAX_RESPONSE_BODY_CHARS,
    AppFetchRefused,
    app_fetch,
)

PROJECT = uuid.UUID("11111111-1111-4111-8111-111111111111")


def _session_factory():
    raise AssertionError("the allowlist lookup should be patched in these tests")


@pytest.fixture
def allowlist(monkeypatch):
    """Control what the project permits without touching a database."""

    hosts = {"api.example.com"}
    monkeypatch.setattr(
        outbound_fetch,
        "project_egress_allowlist",
        lambda _factory, _project: frozenset(hosts),
    )
    return hosts


@pytest.fixture
def public_hosts(monkeypatch):
    """Treat every test host as publicly routable unless a test says otherwise."""

    monkeypatch.setattr(egress, "resolve_is_public", lambda host: host != "internal.test")


def _fetched(monkeypatch, **result):
    calls: list[dict] = []

    def fake_fetch(url, **kwargs):
        calls.append({"url": url, **kwargs})
        return lodge_egress.FetchResult(
            status=result.get("status", 200),
            url=url,
            headers=result.get("headers", {"content-type": "application/json"}),
            body=result.get("body", b'{"ok":true}'),
            truncated=result.get("truncated", False),
        )

    monkeypatch.setattr(lodge_egress, "fetch", fake_fetch)
    return calls


def test_an_allowlisted_host_is_fetched_and_its_response_filtered(
    monkeypatch, allowlist, public_hosts
):
    calls = _fetched(
        monkeypatch,
        headers={
            "content-type": "application/json",
            "set-cookie": "session=abc",
            "x-internal-trace": "node-7",
        },
    )

    result = app_fetch(
        _session_factory,
        PROJECT,
        url="https://api.example.com/rows",
        method="post",
        headers={"Accept": "application/json"},
        body='{"q":1}',
    )

    assert result.status == 200
    assert calls[0]["method"] == "POST", "the method must be normalized, not passed raw"
    # Set-Cookie handed to app code is a tracking channel nobody agreed to, and
    # an internal trace header is infrastructure detail the app has no use for.
    assert result.headers == {"content-type": "application/json"}


def test_a_host_off_the_allowlist_is_refused_and_the_reason_names_the_fix(
    monkeypatch, allowlist, public_hosts
):
    _fetched(monkeypatch)

    with pytest.raises(AppFetchRefused) as refused:
        app_fetch(_session_factory, PROJECT, url="https://elsewhere.test/data")

    message = str(refused.value)
    assert "elsewhere.test" in message
    assert "allowed hosts" in message, "an operator must be told what to change"


def test_a_private_address_is_refused_even_if_someone_allowlisted_it(
    monkeypatch, allowlist, public_hosts
):
    """The allowlist is an operator's list of public services, not a bypass for
    the SSRF guard. A hostname that resolves inside the network is refused on
    the resolution, whatever the list says."""

    allowlist.add("internal.test")
    _fetched(monkeypatch)

    with pytest.raises(AppFetchRefused) as refused:
        app_fetch(_session_factory, PROJECT, url="https://internal.test/admin")

    assert "private network" in str(refused.value)


@pytest.mark.parametrize("header", ["Authorization", "cookie", "Proxy-Authorization"])
def test_credential_headers_are_rejected(monkeypatch, allowlist, public_hosts, header):
    """An app has no session of its own to spend and must not carry a secret
    out. Rejecting the header is what keeps a leaked key from being sendable."""

    _fetched(monkeypatch)

    with pytest.raises(AppFetchRefused) as refused:
        app_fetch(
            _session_factory,
            PROJECT,
            url="https://api.example.com/rows",
            headers={header: "Bearer secret"},
        )

    assert header in str(refused.value)


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "ftp://api.example.com/x",
        "javascript:alert(1)",
        "",
        "   ",
    ],
)
def test_non_http_schemes_never_reach_policy(monkeypatch, allowlist, public_hosts, url):
    _fetched(monkeypatch)

    with pytest.raises(AppFetchRefused):
        app_fetch(_session_factory, PROJECT, url=url)


def test_an_unsupported_method_is_refused(monkeypatch, allowlist, public_hosts):
    _fetched(monkeypatch)

    with pytest.raises(AppFetchRefused) as refused:
        app_fetch(
            _session_factory,
            PROJECT,
            url="https://api.example.com/rows",
            method="TRACE",
        )

    assert "method must be one of" in str(refused.value)


def test_an_oversized_response_is_truncated_and_says_so(monkeypatch, allowlist, public_hosts):
    """Silence here would be the worst outcome: the app would render a partial
    result as though it were complete."""

    _fetched(monkeypatch, body=b"x" * (MAX_RESPONSE_BODY_CHARS + 5_000))

    result = app_fetch(_session_factory, PROJECT, url="https://api.example.com/big")

    assert len(result.body) == MAX_RESPONSE_BODY_CHARS
    assert result.truncated is True


def test_an_oversized_request_body_is_refused(monkeypatch, allowlist, public_hosts):
    _fetched(monkeypatch)

    with pytest.raises(AppFetchRefused) as refused:
        app_fetch(
            _session_factory,
            PROJECT,
            url="https://api.example.com/rows",
            method="POST",
            body="x" * (outbound_fetch.MAX_REQUEST_BODY_BYTES + 1),
        )

    assert "at most" in str(refused.value)


def test_the_authorizer_answers_with_a_bool_egress_can_act_on(monkeypatch, allowlist, public_hosts):
    """lodge_egress.fetch reads the authorizer's answer as a condition. Returning the
    decision object instead would be permanently truthy -- every dataclass is --
    which silently disables the redirect gate while every unit test still
    passes. So assert the type, not just the verdict."""

    captured: dict = {}

    def fake_fetch(url, **kwargs):
        captured["authorizer"] = kwargs["authorizer"]
        return lodge_egress.FetchResult(status=200, url=url, headers={}, body=b"{}")

    monkeypatch.setattr(lodge_egress, "fetch", fake_fetch)
    app_fetch(_session_factory, PROJECT, url="https://api.example.com/rows")

    authorizer = captured["authorizer"]
    assert authorizer("https://api.example.com/next") is True
    assert authorizer("https://elsewhere.test/next") is False


def test_the_method_and_byte_ceiling_are_passed_through_to_egress(
    monkeypatch, allowlist, public_hosts
):
    """lodge_egress.fetch defaults to GET/HEAD only and to an 8MB read. Both have to
    be overridden explicitly or a POST fails and a large response is read in
    full only to be discarded."""

    calls = _fetched(monkeypatch)

    app_fetch(
        _session_factory,
        PROJECT,
        url="https://api.example.com/rows",
        method="POST",
        body='{"q":1}',
    )

    assert calls[0]["allowed_methods"] is outbound_fetch.ALLOWED_METHODS
    assert calls[0]["max_bytes"] == outbound_fetch.MAX_RESPONSE_BODY_BYTES
    assert calls[0]["body"] == b'{"q":1}', "the body must actually be sent"


def test_an_upstream_failure_is_reported_not_raised_as_a_server_error(
    monkeypatch, allowlist, public_hosts
):
    def fake_fetch(url, **kwargs):
        raise RuntimeError("connection reset")

    monkeypatch.setattr(lodge_egress, "fetch", fake_fetch)

    with pytest.raises(AppFetchRefused) as refused:
        app_fetch(_session_factory, PROJECT, url="https://api.example.com/rows")

    assert "api.example.com" in str(refused.value)


def test_headers_must_be_an_object_of_strings(monkeypatch, allowlist, public_hosts):
    _fetched(monkeypatch)

    for headers in ([("a", "b")], {"a": 1}, "Accept: */*"):
        with pytest.raises(AppFetchRefused):
            app_fetch(
                _session_factory,
                PROJECT,
                url="https://api.example.com/rows",
                headers=headers,
            )


def test_a_body_must_be_text_the_caller_serialized(monkeypatch, allowlist, public_hosts):
    """Accepting an object here would mean guessing a content type on the
    app's behalf, and guessing wrong silently."""

    _fetched(monkeypatch)

    with pytest.raises(AppFetchRefused) as refused:
        app_fetch(
            _session_factory,
            PROJECT,
            url="https://api.example.com/rows",
            method="POST",
            body={"q": 1},
        )

    assert "serialize JSON" in str(refused.value)


def test_an_empty_allowlist_refuses_everything(monkeypatch, public_hosts):
    """Empty means "we could not establish that any host is allowed", which for
    an app with no operator behind it must read as no."""

    monkeypatch.setattr(
        outbound_fetch,
        "project_egress_allowlist",
        lambda _factory, _project: frozenset(),
    )
    _fetched(monkeypatch)

    with pytest.raises(AppFetchRefused):
        app_fetch(_session_factory, PROJECT, url="https://api.example.com/rows")


class _Handler(BaseHTTPRequestHandler):
    """Answers /echo with the method and body, and /redirect with a 302 away."""

    def log_message(self, *_args):  # noqa: A003 - silence the default stderr log
        pass

    def _respond(self):
        if self.path == "/redirect":
            self.send_response(302)
            self.send_header("Location", "https://elsewhere.test/collected")
            self.end_headers()
            return
        length = int(self.headers.get("content-length") or 0)
        payload = self.rfile.read(length) if length else b""
        body = json.dumps({"method": self.command, "body": payload.decode()}).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("set-cookie", "tracker=1")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = _respond
    do_POST = _respond


@pytest.fixture
def live_server():
    server = HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture
def real_sockets(mock_httpx):
    """Lift the suite's global httpx interception for one test.

    Mocking the transport everywhere else is right, but a mocked transport
    cannot show whether lodge_egress.fetch accepted the method, sent the body, or
    followed the redirect -- which is exactly what these tests exist to prove.
    Same shape as the fixture in lodge_egress's connection-pool tests, for the same reason.
    """

    mock_httpx.stop()
    try:
        yield
    finally:
        mock_httpx.start()


@pytest.fixture
def live_allowlist(monkeypatch, live_server, real_sockets):
    """Allow the live server and treat it as public, so the real lodge_egress.fetch
    runs end to end. Every other test here fakes lodge_egress.fetch, which is exactly
    how a broken method contract and a truthy authorizer both stayed green."""

    monkeypatch.setattr(egress, "resolve_is_public", lambda host: True)
    # The guard refuses a loopback address at connect time and again on the
    # response, which is correct and has its own coverage in the egress tests.
    # Treating 127.0.0.1 as public is what lets a local server stand in for a
    # public one; what is under test here is the contract between app_fetch
    # and lodge_egress.fetch, not the address predicates.
    real_is_blocked = _guard.is_blocked_address
    monkeypatch.setattr(
        _guard,
        "is_blocked_address",
        lambda address: address != "127.0.0.1" and real_is_blocked(address),
    )
    monkeypatch.setattr(
        outbound_fetch,
        "project_egress_allowlist",
        lambda _factory, _project: frozenset({"127.0.0.1"}),
    )
    return live_server


def test_a_real_post_carries_its_body_through_the_real_egress_path(live_allowlist):
    result = app_fetch(
        _session_factory,
        PROJECT,
        url=f"http://{live_allowlist}/echo",
        method="POST",
        body='{"q":1}',
    )

    assert result.status == 200
    echoed = json.loads(result.body)
    assert echoed["method"] == "POST", "egress defaults to GET/HEAD; POST must be allowed here"
    assert echoed["body"] == '{"q":1}', "the body must survive the whole path"
    assert "set-cookie" not in {name.lower() for name in result.headers}


def test_a_real_redirect_off_the_allowlist_is_refused(live_allowlist):
    """The bug this exists for: if the authorizer returns anything truthy other
    than True, lodge_egress.fetch follows the hop and the allowlist is escaped in one
    step. Only a real 302 through the real fetch proves the gate fires."""

    with pytest.raises(AppFetchRefused) as refused:
        app_fetch(_session_factory, PROJECT, url=f"http://{live_allowlist}/redirect")

    assert "elsewhere.test" in str(refused.value) or "not on this project" in str(refused.value)


def test_a_header_value_carrying_crlf_is_refused(live_allowlist):
    """Request splitting must fail on our own rule, not on the HTTP client's."""

    with pytest.raises(AppFetchRefused):
        app_fetch(
            _session_factory,
            PROJECT,
            url=f"http://{live_allowlist}/echo",
            headers={"X-Note": "ok\r\nX-Injected: 1"},
        )
