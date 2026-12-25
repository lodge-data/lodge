"""ZoomInfo sign-in, saved searches, and error handling against recorded-shape responses."""

import asyncio
import json

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from backend.core.connectors.providers.rest_api import ProviderApiError, categorize
from backend.core.connectors.providers.zoominfo.auth import (
    ZoomInfoTokens,
    credential_problem,
)
from backend.core.connectors.providers.zoominfo.client import ZOOMINFO
from backend.core.connectors.providers.zoominfo.searches import parse_searches
from backend.core.connectors.sources.base import SyncMode
from backend.core.connectors.sources.errors import ConnectorErrorKind
from backend.core.connectors.sources.zoominfo import ZoomInfoSource
from backend.tests.unit.misc._http_json_test_helpers import drain_stream
from backend.tests.unit.misc.rest_provider_fakes import ProviderRouter, Route, body
from backend.tests.unit.misc.zoominfo_fakes import (
    PASSWORD_CREDENTIALS,
    USERNAME,
    fresh_tokens,  # noqa: F401
    install,
    sign_in,
    zi,
)

SEARCHES = json.dumps(
    [
        {
            "name": "Athletic directors",
            "type": "contact",
            "filters": {"jobTitle": "Director of Athletics", "managementLevel": "directors"},
        },
        {"name": "Big Ten schools", "type": "company", "filters": {"companyName": "University"}},
    ]
)


def source():
    zoominfo = ZoomInfoSource(PASSWORD_CREDENTIALS, {"searches": SEARCHES})
    committed: list[tuple[str, list[dict]]] = []
    zoominfo.sync.commit = lambda stream, label, rows: committed.append((stream, list(rows)))
    return zoominfo, committed


def stream_named(zoominfo, name):
    return next(stream for stream in zoominfo.streams() if stream.name == name)


@pytest.mark.parametrize(
    ("credentials", "problem"),
    [
        ({"username": USERNAME, "password": "pw"}, None),
        ({"username": USERNAME, "client_id": "id", "private_key": "key"}, None),
        ({"password": "pw"}, "username"),
        ({"username": USERNAME}, "password, or the client ID"),
        ({"username": USERNAME, "client_id": "id"}, "both the client ID and the private key"),
        ({"username": USERNAME, "password": "pw", "client_id": "id"}, "not both"),
    ],
)
def test_credentials_are_one_of_two_complete_shapes(credentials, problem):
    found = credential_problem(credentials)
    assert (found is None) if problem is None else (problem in found)


def test_sign_in_is_cached_until_it_nears_expiry():
    clock = [0.0]
    posts: list[dict] = []

    def post(url, **kwargs):
        import httpx

        posts.append({"url": url, **kwargs})
        return httpx.Response(200, json={"success": True, "jwt": f"jwt-{len(posts)}"})

    tokens = ZoomInfoTokens(
        ZOOMINFO, lambda _action: PASSWORD_CREDENTIALS, clock=lambda: clock[0], http_post=post
    )

    assert tokens("read") == tokens("read") == "jwt-1"
    assert len(posts) == 1
    assert posts[0]["url"] == "https://api.zoominfo.com/authenticate"
    assert posts[0]["json"] == {"username": USERNAME, "password": "correct horse"}

    clock[0] = 54 * 60
    assert tokens("read") == "jwt-1"
    clock[0] = 56 * 60
    assert tokens("read") == "jwt-2"
    assert len(posts) == 2


def test_different_credentials_never_share_a_token():
    import httpx

    posts = []

    def post(url, **kwargs):
        posts.append(kwargs["json"]["username"])
        return httpx.Response(200, json={"jwt": f"jwt-{len(posts)}"})

    first = ZoomInfoTokens(
        ZOOMINFO, lambda _a: {"username": "a@x.com", "password": "1"}, http_post=post
    )
    second = ZoomInfoTokens(
        ZOOMINFO, lambda _a: {"username": "b@x.com", "password": "1"}, http_post=post
    )
    assert (first("read"), second("read")) == ("jwt-1", "jwt-2")


def test_key_sign_in_sends_a_signed_assertion_and_no_password():
    import httpx

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    # Keys pasted into a form arrive indented on every line.
    pasted = "\n".join("   " + line for line in pem.splitlines())
    sent = {}

    def post(url, **kwargs):
        sent.update(kwargs)
        return httpx.Response(200, json={"jwt": "jwt-key"})

    tokens = ZoomInfoTokens(
        ZOOMINFO,
        lambda _a: {"username": USERNAME, "client_id": "client-9", "private_key": pasted},
        now=lambda: 1_700_000_000,
        http_post=post,
    )

    assert tokens("read") == "jwt-key"
    assert sent["json"] is None
    assertion = sent["headers"]["Authorization"].removeprefix("Bearer ")
    claims = jwt.decode(
        assertion,
        key.public_key(),
        algorithms=["RS256"],
        audience="enterprise_api",
        options={"verify_exp": False},
    )
    assert claims["iss"] == "api-client@zoominfo.com"
    assert claims["client_id"] == "client-9" and claims["username"] == USERNAME
    assert claims["exp"] - claims["iat"] == 300


def test_unreadable_private_key_asks_to_reconnect():
    tokens = ZoomInfoTokens(
        ZOOMINFO,
        lambda _a: {"username": USERNAME, "client_id": "c", "private_key": "not a key"},
        http_post=lambda *a, **k: pytest.fail("no request should be sent"),
    )
    with pytest.raises(ProviderApiError, match="private key could not be read") as error:
        tokens("read")
    assert categorize(error.value).kind == ConnectorErrorKind.AUTH_REVOKED


def test_rejected_sign_in_is_final_and_categorized_as_revoked(monkeypatch):
    router = ProviderRouter(
        [Route("POST", "/authenticate", status=401, body=zi("authenticate_rejected"))]
    )
    install(router, monkeypatch)
    zoominfo, _ = source()

    ok, message = zoominfo.check_connection()

    assert not ok and "rejected the sign-in" in message
    assert len(router.requests) == 1


def test_a_401_from_the_api_signs_in_again_and_repeats_the_request_once(monkeypatch):
    router = ProviderRouter(
        [
            sign_in(),
            Route("GET", "/lookup/usage", status=401, body=zi("authenticate_rejected")),
            sign_in("authenticate_second"),
            Route("GET", "/lookup/usage", body=zi("usage")),
        ]
    )
    install(router, monkeypatch)
    zoominfo, _ = source()

    assert zoominfo.check_connection() == (True, None)

    sent = router.sent("GET", "/lookup/usage")
    assert [r.headers["Authorization"] for r in sent] == ["Bearer jwt-1", "Bearer jwt-2"]
    assert len(router.sent("POST", "/authenticate")) == 2
    assert router.routes == []


def test_a_second_401_is_reported_not_looped(monkeypatch):
    router = ProviderRouter(
        [
            sign_in(),
            Route("GET", "/lookup/usage", status=401, body=zi("authenticate_rejected")),
            sign_in("authenticate_second"),
            Route("GET", "/lookup/usage", status=401, body=zi("authenticate_rejected")),
        ]
    )
    install(router, monkeypatch)
    zoominfo, _ = source()

    ok, message = zoominfo.check_connection()

    assert not ok and "HTTP 401" in message
    assert len(router.requests) == 4


def test_contact_search_reads_every_page_into_a_table_without_contact_details(monkeypatch):
    router = ProviderRouter(
        [
            sign_in(),
            Route("POST", "/search/contact", body=zi("contact_search_page_1")),
            Route("POST", "/search/contact", body=zi("contact_search_page_2")),
        ]
    )
    install(router, monkeypatch)
    zoominfo, committed = source()

    records = asyncio.run(
        drain_stream(stream_named(zoominfo, "search_athletic_directors"), SyncMode.FULL_REFRESH)
    )

    assert len(records) == 3
    first, second = router.sent("POST", "/search/contact")
    assert body(first) == {
        "jobTitle": "Director of Athletics",
        "managementLevel": "directors",
        "rpp": 100,
        "page": 1,
    }
    assert body(second)["page"] == 2
    assert first.headers["Authorization"] == "Bearer jwt-1"
    [(stream, rows)] = committed
    assert stream == "search_athletic_directors"
    assert [row["id"] for row in rows] == [100000001, 100000002, 100000003]
    assert rows[0]["firstName"] == "Person" and rows[0]["hasEmail"] is True
    assert json.loads(rows[0]["company"]) == {"id": 200001, "name": "Otters Athletics"}
    # Search never returns the details enrichment sells.
    assert not {"email", "phone", "mobilePhone"} & set(rows[0])
    assert json.loads(rows[2]["_lodge_source_json"])["lastName"] == "Three"


def test_company_search_uses_the_company_endpoint(monkeypatch):
    router = ProviderRouter(
        [sign_in(), Route("POST", "/search/company", body=zi("company_search"))]
    )
    install(router, monkeypatch)
    zoominfo, committed = source()

    asyncio.run(
        drain_stream(stream_named(zoominfo, "search_big_ten_schools"), SyncMode.FULL_REFRESH)
    )

    assert body(router.sent("POST", "/search/company")[0])["companyName"] == "University"
    assert [row["name"] for row in committed[0][1]] == [
        "Larkmoor University",
        "Larkmoor School of Music",
    ]


def test_a_search_with_no_matches_writes_no_rows_and_succeeds(monkeypatch):
    router = ProviderRouter([sign_in(), Route("POST", "/search/contact", body=zi("search_empty"))])
    install(router, monkeypatch)
    zoominfo, committed = source()

    records = asyncio.run(
        drain_stream(stream_named(zoominfo, "search_athletic_directors"), SyncMode.FULL_REFRESH)
    )

    assert records == [] and not any(rows for _, rows in committed)


def test_pagination_ceiling_is_explained_instead_of_returning_a_partial_table(monkeypatch):
    router = ProviderRouter(
        [
            sign_in(),
            Route("POST", "/search/contact", body=zi("contact_search_page_1")),
            Route("POST", "/search/contact", status=400, body=zi("error_pagination")),
        ]
    )
    install(router, monkeypatch)
    zoominfo, committed = source()

    with pytest.raises(ProviderApiError, match="Add filters so the search matches fewer"):
        asyncio.run(
            drain_stream(stream_named(zoominfo, "search_athletic_directors"), SyncMode.FULL_REFRESH)
        )
    assert committed == []


def test_pages_that_stop_early_fail_instead_of_dropping_records(monkeypatch):
    router = ProviderRouter([sign_in(), Route("POST", "/search/contact", body=zi("search_short"))])
    install(router, monkeypatch)
    zoominfo, _ = source()

    with pytest.raises(ProviderApiError, match="stopped returning pages after 0"):
        asyncio.run(
            drain_stream(stream_named(zoominfo, "search_athletic_directors"), SyncMode.FULL_REFRESH)
        )


@pytest.mark.parametrize(
    ("status", "kind"),
    [
        (400, ConnectorErrorKind.CONFIG_INVALID),
        (401, ConnectorErrorKind.AUTH_REVOKED),
        (403, ConnectorErrorKind.PERMISSION_DRIFT),
        (429, ConnectorErrorKind.RATE_LIMITED),
        (500, ConnectorErrorKind.UPSTREAM_5XX),
    ],
)
def test_provider_failures_are_categorized(status, kind):
    error = ZOOMINFO.fail("ZoomInfo rejected the request.", status_code=status)
    assert ZoomInfoSource.categorize_error(error).kind == kind


def test_invalid_search_field_is_a_configuration_error_with_zoominfos_reason(monkeypatch):
    router = ProviderRouter(
        [sign_in(), Route("POST", "/search/contact", status=400, body=zi("error_invalid_fields"))]
    )
    install(router, monkeypatch)
    zoominfo, _ = source()

    with pytest.raises(ProviderApiError) as error:
        asyncio.run(
            drain_stream(stream_named(zoominfo, "search_athletic_directors"), SyncMode.FULL_REFRESH)
        )

    assert "There are invalid fields in your request" in str(error.value)
    assert ZoomInfoSource.categorize_error(error.value).kind == ConnectorErrorKind.CONFIG_INVALID


def test_rate_limit_waits_for_retry_after_then_succeeds(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda _seconds: None)
    router = ProviderRouter(
        [
            sign_in(),
            Route(
                "GET",
                "/lookup/usage",
                status=429,
                body=zi("error_rate_limit"),
                headers={"Retry-After": "1"},
            ),
            Route("GET", "/lookup/usage", body=zi("usage")),
        ]
    )
    install(router, monkeypatch)
    zoominfo, _ = source()

    assert zoominfo.check_connection() == (True, None)


def test_streams_and_table_names_cover_each_search_and_the_enriched_table():
    zoominfo, _ = source()

    assert [stream.name for stream in zoominfo.streams()] == [
        "search_athletic_directors",
        "search_big_ten_schools",
        "enriched_contacts",
    ]
    assert ZoomInfoSource.predict_table_names({"searches": SEARCHES}) == [
        "ZoomInfo Athletic directors",
        "ZoomInfo Big Ten schools",
        "ZoomInfo Enriched Contacts",
    ]


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        (None, "at least one saved search"),
        ("[]", "at least one saved search"),
        ("{not json", "valid JSON"),
        ('[{"name": "A", "type": "deal", "filters": {"x": 1}}]', "type contact or company"),
        ('[{"name": "A", "type": "contact", "filters": {}}]', "at least one filter"),
        ('[{"name": "A", "type": "contact", "filters": {"rpp": 5}}]', "cannot use"),
        ('[{"name": "A", "type": "contact", "filters": {"a b": 5}}]', "cannot use"),
        ('[{"name": "A", "type": "contact", "filters": {"x": {"y": 1}}}]', "must be text"),
        ('[{"name": "A", "type": "contact", "filters": {"x": 1}, "extra": 1}]', "unknown fields"),
        (
            '[{"name": "A b", "type": "contact", "filters": {"x": 1}},'
            '{"name": "a-b", "type": "company", "filters": {"x": 1}}]',
            "same table",
        ),
        ('[{"name": "!!!", "type": "contact", "filters": {"x": 1}}]', "letters or numbers"),
    ],
)
def test_invalid_search_definitions_are_refused_with_the_reason(raw, message):
    with pytest.raises(ValueError, match=message):
        parse_searches(raw)


def test_a_source_cannot_be_built_without_searches_or_with_incomplete_credentials():
    with pytest.raises(ValueError, match="at least one saved search"):
        ZoomInfoSource(PASSWORD_CREDENTIALS, {})
    with pytest.raises(ValueError, match="Enter the password"):
        ZoomInfoSource({"username": USERNAME}, {"searches": SEARCHES})


def test_spec_guides_setup_and_marks_secrets():
    spec = ZoomInfoSource.spec()
    assert spec.setup_guide is not None
    steps = " ".join(spec.setup_guide.steps)
    for click_path in (
        "Admin Portal, then User Management, then Users",
        "Admin Portal, then Integrations, then API & Webhooks",
        "Generate New Token",
    ):
        assert click_path in steps
    assert [
        name
        for name, field in spec.credentials_schema["properties"].items()
        if field.get("x-lodge-secret")
    ] == [
        "password",
        "private_key",
    ]
    assert spec.config_schema["properties"]["max_enrich_per_run"]["default"] == 25
    assert not [step for step in spec.setup_guide.steps if "—" in step or "–" in step]
