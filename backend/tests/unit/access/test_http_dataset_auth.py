from __future__ import annotations

import base64

import pytest

import backend.core.connectors.sources.http_dataset.source as http_dataset_source
from backend.core.connectors.sources.http_dataset.auth import (
    DatasetAuthConfigError,
    build_dataset_auth,
)
from backend.core.connectors.sources.http_dataset.source import (
    HttpDatasetConfigError,
    HttpDatasetSource,
)
from backend.core.connectors.sources.http_dataset.transport import (
    BrowserCompatibleResponse,
)

_URL = "https://kenpom.com/fanmatch.php"


def test_no_auth_adds_nothing() -> None:
    auth = build_dataset_auth({}, {}, dataset_url=_URL)
    assert auth.headers_for(_URL) == {}
    assert auth.url_for(_URL) == _URL


def test_api_key_header_sets_header_with_optional_prefix() -> None:
    auth = build_dataset_auth(
        {"auth_type": "api_key_header", "auth_header_name": "X-API-Key"},
        {"api_key": "secret-key"},
        dataset_url=_URL,
    )
    assert auth.headers_for(_URL) == {"X-API-Key": "secret-key"}

    prefixed = build_dataset_auth(
        {
            "auth_type": "api_key_header",
            "auth_header_name": "Authorization",
            "auth_value_prefix": "Token ",
        },
        {"api_key": "secret-key"},
        dataset_url=_URL,
    )
    assert prefixed.headers_for(_URL) == {"Authorization": "Token secret-key"}


def test_api_key_query_appends_param_without_clobbering_existing() -> None:
    auth = build_dataset_auth(
        {"auth_type": "api_key_query", "auth_query_param": "api_key"},
        {"api_key": "secret-key"},
        dataset_url=_URL,
    )
    # Existing query params (e.g. a KenPom email) are preserved; the key is added.
    out = auth.url_for("https://kenpom.com/fanmatch.php?email=a%40b.com")
    assert out == "https://kenpom.com/fanmatch.php?email=a%40b.com&api_key=secret-key"


def test_bearer_sets_authorization_header() -> None:
    auth = build_dataset_auth(
        {"auth_type": "bearer"},
        {"api_key": "tok-123"},
        dataset_url=_URL,
    )
    assert auth.headers_for(_URL) == {"Authorization": "Bearer tok-123"}


def test_basic_encodes_username_and_password() -> None:
    auth = build_dataset_auth(
        {"auth_type": "basic", "auth_username": "user@site.com"},
        {"password": "pw"},
        dataset_url=_URL,
    )
    expected = base64.b64encode(b"user@site.com:pw").decode("ascii")
    assert auth.headers_for(_URL) == {"Authorization": f"Basic {expected}"}


def test_credential_is_scoped_to_the_dataset_host() -> None:
    # A redirect to another host must not receive the credential.
    header_auth = build_dataset_auth(
        {"auth_type": "api_key_header", "auth_header_name": "X-API-Key"},
        {"api_key": "secret-key"},
        dataset_url=_URL,
    )
    assert header_auth.headers_for("https://evil.example/collect") == {}
    assert header_auth.headers_for("https://kenpom.com/other") == {"X-API-Key": "secret-key"}

    query_auth = build_dataset_auth(
        {"auth_type": "api_key_query", "auth_query_param": "api_key"},
        {"api_key": "secret-key"},
        dataset_url=_URL,
    )
    other = "https://evil.example/collect"
    assert query_auth.url_for(other) == other  # unchanged: key not appended off-host


@pytest.mark.parametrize(
    ("config", "credentials", "match"),
    [
        ({"auth_type": "nonsense"}, {}, "auth_type must be one of"),
        (
            {"auth_type": "api_key_header"},
            {"api_key": "k"},
            "auth_header_name is required",
        ),
        (
            {"auth_type": "api_key_header", "auth_header_name": "X"},
            {},
            "credentials.api_key is required",
        ),
        (
            {"auth_type": "api_key_query"},
            {"api_key": "k"},
            "auth_query_param is required",
        ),
        ({"auth_type": "bearer"}, {}, "credentials.api_key is required"),
        ({"auth_type": "basic"}, {"password": "p"}, "auth_username is required"),
        (
            {"auth_type": "basic", "auth_username": "u"},
            {},
            "credentials.password is required",
        ),
    ],
)
def test_misconfigured_auth_raises(config, credentials, match) -> None:
    config = {**config}
    with pytest.raises(DatasetAuthConfigError, match=match):
        build_dataset_auth(config, credentials, dataset_url=_URL)


def test_https_downgrade_same_host_drops_credential() -> None:
    # A same-host https->http redirect must not re-send the credential in cleartext.
    auth = build_dataset_auth(
        {"auth_type": "api_key_header", "auth_header_name": "X-API-Key"},
        {"api_key": "secret-key"},
        dataset_url=_URL,
    )
    assert auth.headers_for("http://kenpom.com/x") == {}
    assert auth.headers_for("https://kenpom.com/x") == {"X-API-Key": "secret-key"}

    query_auth = build_dataset_auth(
        {"auth_type": "api_key_query", "auth_query_param": "api_key"},
        {"api_key": "secret-key"},
        dataset_url=_URL,
    )
    assert query_auth.url_for("http://kenpom.com/x") == "http://kenpom.com/x"


def test_categorize_error_redacts_query_param_key_on_sync_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import httpx

    monkeypatch.setattr(http_dataset_source, "_public_url", lambda value: value)
    source = HttpDatasetSource(
        {"api_key": "secret-key"},
        {
            "dataset_url": "https://kenpom.com/fanmatch.php?email=a%40b.com",
            "data_format": "json",
            "output_table_name": "Fanmatch",
            "primary_key": ["url"],
            "auth_type": "api_key_query",
            "auth_query_param": "api_key",
        },
    )
    leaked_url = "https://kenpom.com/fanmatch.php?email=a%40b.com&api_key=secret-key"
    request = httpx.Request("GET", leaked_url)
    response = httpx.Response(401, request=request)
    exc = httpx.HTTPStatusError(
        f"Client error '401 Unauthorized' for url '{leaked_url}'",
        request=request,
        response=response,
    )
    # The sync path routes errors through source.categorize_error (instance-bound
    # via dispatch); the key must not survive into the persisted message.
    error = source.categorize_error(exc)
    assert error.message is not None
    assert "secret-key" not in error.message
    assert "api_key=[REDACTED]" in error.message


def test_redact_masks_query_param_key_in_error_text() -> None:
    auth = build_dataset_auth(
        {"auth_type": "api_key_query", "auth_query_param": "api_key"},
        {"api_key": "secret-key"},
        dataset_url=_URL,
    )
    leaked = "Client error '401' for url 'https://kenpom.com/x?api_key=secret-key'"
    assert "secret-key" not in auth.redact(leaked)
    assert "***" in auth.redact(leaked)


def test_auth_requires_https_dataset_url() -> None:
    # A credential over plaintext http is refused.
    with pytest.raises(DatasetAuthConfigError, match="must use https"):
        build_dataset_auth(
            {"auth_type": "bearer"},
            {"api_key": "tok"},
            dataset_url="http://kenpom.com/x",
        )


def test_source_construction_surfaces_auth_config_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A misconfigured connector fails at setup as a HttpDatasetConfigError, not
    # on the first request.
    monkeypatch.setattr(http_dataset_source, "_public_url", lambda value: value)
    with pytest.raises(HttpDatasetConfigError, match="credentials.api_key is required"):
        HttpDatasetSource(
            {},
            {
                "dataset_url": _URL,
                "data_format": "json",
                "output_table_name": "Fanmatch",
                "primary_key": ["url"],
                "auth_type": "bearer",
            },
        )


def test_credentials_schema_exposes_encrypted_secret_fields() -> None:
    creds = HttpDatasetSource.spec().credentials_schema["properties"]
    assert set(creds) == {"api_key", "password"}
    assert creds["api_key"]["format"] == "password"
    assert creds["api_key"]["x-lodge-secret"] is True
    assert creds["password"]["x-lodge-secret"] is True
    auth_enum = HttpDatasetSource.spec().config_schema["properties"]["auth_type"]["enum"]
    assert auth_enum == ["none", "api_key_header", "api_key_query", "bearer", "basic"]


@pytest.mark.asyncio
async def test_browser_compatible_fetch_receives_scoped_auth(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(http_dataset_source, "_public_url", lambda value: value)
    calls: list[dict[str, object]] = []

    def fake_fetch(url: str, **kwargs: object) -> BrowserCompatibleResponse:
        calls.append({"url": url, **kwargs})
        return BrowserCompatibleResponse(body=b"id,name\n1,Ada\n", content_type="text/csv")

    monkeypatch.setattr(http_dataset_source, "fetch_browser_compatible", fake_fetch)
    source = HttpDatasetSource(
        {"api_key": "secret-key"},
        {
            "dataset_url": "https://kenpom.com/data.csv",
            "data_format": "csv",
            "output_table_name": "Data",
            "primary_key": ["id"],
            "request_profile": "browser_compatible",
            "auth_type": "api_key_header",
            "auth_header_name": "X-API-Key",
        },
    )

    _ = [record async for record in source.streams()[0].read_records("full_refresh")]

    passed_auth = calls[0]["auth"]
    assert passed_auth.headers_for("https://kenpom.com/data.csv") == {"X-API-Key": "secret-key"}
