"""Unit tests for the Firecrawl connector source."""

# ruff: noqa: F403,F405,I001

from __future__ import annotations

from backend.tests.unit.pipelines.firecrawl_connector_helpers import *  # noqa: F403


def _src(**overrides: Any) -> FirecrawlSource:
    """A source to classify against.

    ``categorize_error`` is an instance method (it names the base URL and the
    configured timeout in connectivity failures), and jobs/dispatch.py always
    calls it instance-bound, so classify through an instance here too.
    """
    return FirecrawlSource(credentials=_creds(), config=_scrape_config(**overrides))


def test_categorize_rate_limit_has_retry_after() -> None:
    response = httpx.Response(
        429,
        headers={"Retry-After": "12"},
        request=httpx.Request("POST", "https://api.firecrawl.dev/v1/search"),
    )
    exc = httpx.HTTPStatusError("rate limited", request=response.request, response=response)
    err = _src().categorize_error(exc)
    assert err.kind == "rate_limited"
    assert err.retry_after == 12


@pytest.mark.parametrize("status", [401, 403])
def test_categorize_auth_failures(status: int) -> None:
    response = httpx.Response(
        status,
        request=httpx.Request("POST", "https://api.firecrawl.dev/v1/search"),
    )
    exc = httpx.HTTPStatusError("nope", request=response.request, response=response)
    err = _src().categorize_error(exc)
    assert err.kind == "auth_revoked"
    assert err.is_terminal is True


@pytest.mark.parametrize("status", [400, 404, 422])
def test_categorize_client_errors_as_config_invalid(status: int) -> None:
    response = httpx.Response(
        status,
        request=httpx.Request("POST", "https://api.firecrawl.dev/v1/search"),
    )
    exc = httpx.HTTPStatusError("bad", request=response.request, response=response)
    err = _src().categorize_error(exc)
    assert err.kind == "config_invalid"


def test_categorize_5xx_as_upstream() -> None:
    response = httpx.Response(
        503,
        request=httpx.Request("POST", "https://api.firecrawl.dev/v1/search"),
    )
    exc = httpx.HTTPStatusError("down", request=response.request, response=response)
    err = _src().categorize_error(exc)
    assert err.kind == "upstream_5xx"
    assert err.is_terminal is False


def test_categorize_config_error_is_terminal() -> None:
    err = _src().categorize_error(FirecrawlConfigError("bad items"))
    assert err.kind == "config_invalid"
    assert err.is_terminal is True


def test_check_connection_accepts_health_and_404(monkeypatch: pytest.MonkeyPatch) -> None:
    src = FirecrawlSource(credentials=_creds(), config=_scrape_config())
    real_client = httpx.Client

    for ok_status in (200, 204, 404):

        def handler(req: httpx.Request, _status: int = ok_status) -> httpx.Response:
            assert req.headers["Authorization"].startswith("Bearer ")
            return httpx.Response(_status)

        transport = httpx.MockTransport(handler)

        def factory(*args: Any, _t: httpx.MockTransport = transport, **kwargs: Any) -> Any:
            kwargs.pop("transport", None)
            return real_client(*args, transport=_t, **kwargs)

        monkeypatch.setattr(httpx, "Client", factory)
        ok, reason = src.check_connection()
        assert ok is True
        assert reason is None


def test_check_connection_reports_auth_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    src = FirecrawlSource(credentials=_creds(), config=_scrape_config())
    real_client = httpx.Client

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(401)

    transport = httpx.MockTransport(handler)

    def factory(*args: Any, **kwargs: Any) -> Any:
        kwargs.pop("transport", None)
        return real_client(*args, transport=transport, **kwargs)

    monkeypatch.setattr(httpx, "Client", factory)
    ok, reason = src.check_connection()
    assert ok is False
    assert reason is not None
    assert "key" in reason.lower()


def test_connect_failure_names_the_unreachable_endpoint() -> None:
    """A connect failure must say which endpoint could not be reached.

    Regression: both connect and read timeouts collapsed into a bare NETWORK
    kind whose message was the exception class name. httpx timeout exceptions
    stringify to "", so the operator's run log read "Transient network error"
    with no endpoint and no remedy, for two failures needing opposite fixes.
    """
    src = _src(api_base_url="http://firecrawl.example.com:3002")

    for exc in (httpx.ConnectTimeout(""), httpx.ConnectError("")):
        err = src.categorize_error(exc)
        assert err.kind == "network"
        assert err.is_terminal is False
        assert err.message is not None
        assert "http://firecrawl.example.com:3002" in err.message
        assert "Could not open a connection" in err.message


def test_read_timeout_names_the_timeout_and_the_remedy() -> None:
    src = _src(api_base_url="http://firecrawl.example.com:3002", request_timeout_seconds=90)

    err = src.categorize_error(httpx.ReadTimeout(""))

    assert err.kind == "network"
    assert err.is_terminal is False
    assert err.message is not None
    assert "http://firecrawl.example.com:3002" in err.message
    assert "90s" in err.message
    assert "request_timeout_seconds" in err.message


def test_connect_and_read_failures_are_distinguishable() -> None:
    """The whole point: two remedies must not share one message."""
    src = _src(api_base_url="http://firecrawl.example.com:3002")

    connect = src.categorize_error(httpx.ConnectTimeout(""))
    read = src.categorize_error(httpx.ReadTimeout(""))

    assert connect.message != read.message


def test_connectivity_message_redacts_url_credentials() -> None:
    """The connectivity messages interpolate api_base_url, which an operator may
    have configured with userinfo. Redaction must happen at construction, not be
    left to whichever caller persists or logs the message."""
    src = _src(api_base_url="http://admin:sup3rs3cret@firecrawl.example.com:3002")

    for exc in (httpx.ConnectTimeout(""), httpx.ReadTimeout("")):
        message = src.categorize_error(exc).message
        assert message is not None
        assert "sup3rs3cret" not in message
        assert "[REDACTED]" in message
        # The host stays visible; redacting it would defeat the whole fix.
        assert "firecrawl.example.com:3002" in message
