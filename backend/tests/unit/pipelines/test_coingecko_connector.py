from __future__ import annotations

import httpx
import pytest

from backend.core.connectors.sources.coingecko import CoinGeckoConfigError, CoinGeckoSource

pytestmark = pytest.mark.unit


def _source_config(days: object | None = None) -> dict[str, object]:
    config: dict[str, object] = {"coin_ids": ["bitcoin"]}
    if days is not None:
        config["days"] = days
    return config


@pytest.mark.parametrize(
    ("raw_days", "expected"),
    [
        (None, "30"),
        (30, "30"),
        ("30", "30"),
        (180, "180"),
        ("180", "180"),
    ],
)
def test_coingecko_normalizes_supported_days_values(
    raw_days: object | None,
    expected: str,
) -> None:
    source = CoinGeckoSource(credentials={}, config=_source_config(raw_days))
    assert source._days == expected


@pytest.mark.parametrize("raw_days", ["365", 365, "max", " MAX "])
def test_coingecko_clamps_pro_only_days_to_keyless_ceiling(raw_days: object) -> None:
    """365 and 'max' are Pro-only on the keyless public tier and come back
    401/429. Clamp them to the largest free window (180) rather than fail
    the sync with a misleading auth error."""
    source = CoinGeckoSource(credentials={}, config=_source_config(raw_days))
    assert source._days == "180"


@pytest.mark.parametrize("raw_days", [True, 2, "2", 30.0, "200", "0", [], {}])
def test_coingecko_rejects_unlisted_days_values(raw_days: object) -> None:
    with pytest.raises(CoinGeckoConfigError, match="config.days must be one of"):
        CoinGeckoSource(credentials={}, config=_source_config(raw_days))


def test_coingecko_classifies_rate_limits_with_retry_after() -> None:
    response = httpx.Response(
        429,
        headers={"Retry-After": "120"},
        request=httpx.Request("GET", "https://api.coingecko.com/api/v3/ping"),
    )
    exc = httpx.HTTPStatusError("too many requests", request=response.request, response=response)

    error = CoinGeckoSource.categorize_error(exc)

    assert error.kind == "rate_limited"
    assert error.is_terminal is False
    assert error.retry_after == 120


def test_coingecko_classifies_config_errors_as_terminal() -> None:
    error = CoinGeckoSource.categorize_error(CoinGeckoConfigError("bad days"))

    assert error.kind == "config_invalid"
    assert error.is_terminal is True


def _http_status_error(status: int, body: str = "boom") -> httpx.HTTPStatusError:
    request = httpx.Request("GET", "https://api.coingecko.com/api/v3/ping")
    response = httpx.Response(status, request=request, text=body)
    return httpx.HTTPStatusError(body, request=request, response=response)


@pytest.mark.parametrize("status", [401, 403])
def test_coingecko_classifies_paid_endpoint_rejection_as_auth_revoked(
    status: int,
) -> None:
    """401/403 from CoinGecko's keyless public endpoints means the
    upstream is refusing access -- typically the shared demo pool being
    throttled (Pro-only ``days`` windows are clamped before the wire).
    Reporting that as ``config_invalid`` is misleading; the JSON shape
    was accepted at save time and the upstream is rejecting access, not
    the config itself."""
    error = CoinGeckoSource.categorize_error(_http_status_error(status))

    assert error.kind == "auth_revoked"
    assert error.is_terminal is True


@pytest.mark.parametrize("status", [400, 404])
def test_coingecko_classifies_bad_request_and_not_found_as_config_invalid(
    status: int,
) -> None:
    """400 (malformed param) and 404 (coin slug doesn't exist) are
    real config issues the operator can fix by editing settings."""
    error = CoinGeckoSource.categorize_error(_http_status_error(status))

    assert error.kind == "config_invalid"
    assert error.is_terminal is True


@pytest.mark.parametrize("status", [405, 409, 410, 418, 451])
def test_coingecko_classifies_other_4xx_as_unknown(status: int) -> None:
    """Other 4xx codes are ambiguous -- don't claim it's the
    operator's configuration when we don't actually know."""
    error = CoinGeckoSource.categorize_error(_http_status_error(status))

    assert error.kind == "unknown"


def test_coingecko_classifies_5xx_as_upstream_error() -> None:
    error = CoinGeckoSource.categorize_error(_http_status_error(503))

    assert error.kind == "upstream_5xx"
    assert error.is_terminal is False
