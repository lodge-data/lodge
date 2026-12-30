"""Slack, Asana, Jira and Dropbox Sign sign in with OAuth and keep their keys.

Each provider has its own token quirks: Slack reports failures as 200 with
``ok: false``, Dropbox Sign repeats ``state`` in the exchange and refreshes at
its own URL, Atlassian tokens reach a site only through its cloud ID.
"""

from __future__ import annotations

from urllib.parse import parse_qs

import httpx
import pytest
from fastapi import HTTPException

from backend.api.connectors.oauth_access import provider_for_access
from backend.core.connectors.oauth.catalog_apps import (
    ASANA_OAUTH,
    DROPBOX_SIGN_OAUTH,
    JIRA_OAUTH,
    SLACK_OAUTH,
)
from backend.core.connectors.oauth.flow import (
    OAuthFlowError,
    OAuthReconnectRequired,
    exchange_code_for_credentials,
    refresh_access_token,
)
from backend.core.connectors.oauth.jira_callback import SITES_CREDENTIAL_KEY, jira_sites
from backend.core.connectors.oauth.providers import (
    OAUTH_PROVIDERS,
    PROVIDER_SIGN_IN_CREDENTIAL_KEY,
)
from backend.core.connectors.oauth.slack_callback import callback_workspace
from backend.core.connectors.sources.registry import SourceRegistry

pytestmark = pytest.mark.unit

CLOUD_ID = "11111111-2222-3333-4444-555555555555"


@pytest.fixture(autouse=True)
def _clients(monkeypatch):
    from backend.config import settings

    monkeypatch.setattr(
        "backend.core.connectors.oauth.platform_apps.platform_app_credentials", lambda _: None
    )
    for key in ("slack", "asana", "jira", "dropbox_sign"):
        monkeypatch.setattr(settings, f"{key}_client_id", f"{key}-id")
        monkeypatch.setattr(settings, f"{key}_client_secret", f"{key}-secret")


def _route(monkeypatch, handler) -> list[httpx.Request]:
    seen: list[httpx.Request] = []
    original_client = httpx.Client

    def _recording(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    def _factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(_recording)
        return original_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "Client", _factory)
    return seen


def test_all_four_providers_are_registered_and_their_sources_take_keys_too() -> None:
    for key in ("slack", "asana", "jira", "dropbox_sign", "hubspot"):
        assert key in OAUTH_PROVIDERS
        spec = SourceRegistry.get(key).spec()
        assert spec.supports_oauth and spec.api_key_alternative
        assert spec.credentials_schema.get("properties"), f"{key} lost its key form"


def test_only_provider_issued_credentials_count_as_provider_sign_in() -> None:
    spec = SourceRegistry.get("slack").spec()
    assert spec.signs_in_with_provider({PROVIDER_SIGN_IN_CREDENTIAL_KEY: True}) is True
    assert spec.signs_in_with_provider({"access_token": "xoxb-pasted"}) is False
    assert spec.signs_in_with_provider(None) is False
    hubspot = SourceRegistry.get("hubspot").spec()
    assert hubspot.signs_in_with_provider({"access_token": "pat-na2-123"}) is False
    assert hubspot.signs_in_with_provider({"access_token": "at", "refresh_token": "rt"}) is True
    assert hubspot.signs_in_with_provider({PROVIDER_SIGN_IN_CREDENTIAL_KEY: True}) is True
    # A provider-only connector is always provider sign-in.
    assert SourceRegistry.get("salesloft").spec().signs_in_with_provider({}) is True


def test_write_scopes_are_asked_for_only_when_changes_are_allowed() -> None:
    # Sending includes messaging a person, matching who clicked, and the /lodge command.
    sending = {"chat:write", "im:write", "mpim:write", "users:read", "users:read.email", "commands"}
    assert not sending & set(provider_for_access(SLACK_OAUTH, ["read"]).scopes)
    assert sending <= set(provider_for_access(SLACK_OAUTH, ["read", "slack.Message.create"]).scopes)
    read_only = provider_for_access(ASANA_OAUTH, ["read"]).scopes
    assert "tasks:write" not in read_only and "stories:write" not in read_only
    assert "tasks:read" in read_only
    # Team names and each person's team role fill the users and teams tables.
    assert {"teams:read", "team_memberships:read"} <= set(read_only)
    assert "tasks:write" in provider_for_access(ASANA_OAUTH, ["read", "asana.Task.update"]).scopes


def test_slack_refusal_reported_as_200_is_an_error(monkeypatch) -> None:
    _route(
        monkeypatch, lambda _: httpx.Response(200, json={"ok": False, "error": "bad_redirect_uri"})
    )
    with pytest.raises(OAuthFlowError, match="bad_redirect_uri"):
        exchange_code_for_credentials(SLACK_OAUTH, "code", "verifier", "https://x/cb")


def test_slack_exchange_sends_no_pkce_and_returns_the_bot_token(monkeypatch) -> None:
    seen = _route(
        monkeypatch,
        lambda _: httpx.Response(
            200,
            json={"ok": True, "access_token": "xoxb-1", "team": {"id": "T0ABC", "name": "Ops"}},
        ),
    )
    response = exchange_code_for_credentials(SLACK_OAUTH, "code", "verifier", "https://x/cb")
    body = parse_qs(seen[0].content.decode())
    assert "code_verifier" not in body
    assert response["access_token"] == "xoxb-1"
    assert callback_workspace(response) == {"workspace_id": "T0ABC"}


def test_slack_org_wide_install_is_refused_with_a_plain_reason() -> None:
    with pytest.raises(HTTPException, match="organization, not a workspace"):
        callback_workspace({"ok": True, "access_token": "xoxb-1", "team": None})


def test_revoked_slack_token_on_refresh_asks_to_reconnect(monkeypatch) -> None:
    _route(monkeypatch, lambda _: httpx.Response(200, json={"ok": False, "error": "token_revoked"}))
    with pytest.raises(OAuthReconnectRequired):
        refresh_access_token(SLACK_OAUTH, "refresh")


def test_dropbox_sign_repeats_state_and_refreshes_at_its_own_url(monkeypatch) -> None:
    seen = _route(
        monkeypatch,
        lambda _: httpx.Response(
            200, json={"access_token": "at", "refresh_token": "rt", "expires_in": 3600}
        ),
    )
    exchange_code_for_credentials(
        DROPBOX_SIGN_OAUTH, "code", "verifier", "https://x/cb", state="s-123"
    )
    assert parse_qs(seen[0].content.decode())["state"] == ["s-123"]
    with pytest.raises(OAuthFlowError, match="state missing"):
        exchange_code_for_credentials(DROPBOX_SIGN_OAUTH, "code", "verifier", "https://x/cb")
    refresh_access_token(DROPBOX_SIGN_OAUTH, "rt")
    assert str(seen[-1].url) == "https://app.hellosign.com/oauth/token?refresh"


def test_jira_sign_in_asks_atlassian_for_offline_access_on_its_api_audience() -> None:
    assert "offline_access" in JIRA_OAUTH.scopes
    assert JIRA_OAUTH.extra_authorize_params["audience"] == "api.atlassian.com"
    assert JIRA_OAUTH.persist_rotating_tokens


def test_jira_sites_keep_only_valid_jira_containers() -> None:
    sites = jira_sites(
        [
            {
                "id": CLOUD_ID,
                "url": "https://plant.atlassian.net",
                "name": "Plant",
                "scopes": ["read:jira-work"],
            },
            {
                "id": CLOUD_ID,
                "url": "https://plant.atlassian.net",
                "name": "Plant wiki",
                "scopes": ["read:confluence-content.all"],
            },
            {
                "id": "not-a-cloud-id",
                "url": "https://x.atlassian.net",
                "scopes": ["read:jira-work"],
            },
            {"id": CLOUD_ID, "url": "https://evil.example", "scopes": ["read:jira-work"]},
        ]
    )
    assert sites == [{"cloud_id": CLOUD_ID, "url": "https://plant.atlassian.net", "name": "Plant"}]


def _jira(credentials: dict):
    return SourceRegistry.get("jira")(
        credentials, {"site_url": "https://plant.atlassian.net", "project_keys": ["OPS"]}
    )


def test_jira_reads_through_the_cloud_api_after_sign_in_and_the_site_with_a_key() -> None:
    signed_in = _jira(
        {
            PROVIDER_SIGN_IN_CREDENTIAL_KEY: True,
            "access_token": "at",
            SITES_CREDENTIAL_KEY: [
                {"cloud_id": CLOUD_ID, "url": "https://plant.atlassian.net", "name": "Plant"}
            ],
        }
    )
    assert signed_in.api.endpoint == f"https://api.atlassian.com/ex/jira/{CLOUD_ID}/rest/api/3"
    assert signed_in.api.headers["Authorization"] == "Bearer at"
    keyed = _jira({"email": "ops@plant.example", "api_token": "tok"})
    assert keyed.api.endpoint == "https://plant.atlassian.net/rest/api/3"
    assert keyed.api.headers["Authorization"].startswith("Basic ")


def test_jira_refuses_a_site_the_sign_in_cannot_reach() -> None:
    with pytest.raises(ValueError, match="can't reach the chosen Jira site"):
        _jira(
            {PROVIDER_SIGN_IN_CREDENTIAL_KEY: True, "access_token": "at", SITES_CREDENTIAL_KEY: []}
        )


def test_dropbox_sign_live_events_need_a_key_connection() -> None:
    source = SourceRegistry.get("dropbox_sign")
    with pytest.raises(ValueError, match="Live Dropbox Sign events need an API key"):
        source(
            {PROVIDER_SIGN_IN_CREDENTIAL_KEY: True, "access_token": "at"},
            {"webhook_enabled": True},
        )
    source({PROVIDER_SIGN_IN_CREDENTIAL_KEY: True, "access_token": "at"}, {})


def test_resource_listings(monkeypatch) -> None:
    from backend.core.connectors.oauth import resources

    def fake_get(url, token, params=None):
        if "conversations.list" in url:
            return {
                "ok": True,
                "channels": [
                    {"id": "C1", "name": "ops", "is_private": False, "is_member": True},
                    {"id": "G2", "name": "leads", "is_private": True, "is_member": False},
                ],
                "response_metadata": {"next_cursor": ""},
            }
        if url.endswith("/workspaces"):
            return {"data": [{"gid": "10", "name": "Acme"}], "next_page": None}
        if url.endswith("/projects"):
            assert params["workspace"] == "10"
            return {
                "data": [{"gid": "20", "name": "Outreach", "team": {"name": "Sales"}}],
                "next_page": {"offset": "abc"},
            }
        if url.endswith("/project/search"):
            assert CLOUD_ID in url
            return {"values": [{"key": "OPS", "name": "Operations"}], "isLast": True}
        raise AssertionError(url)

    monkeypatch.setattr(resources, "_get", fake_get)
    slack = resources.list_resources(
        "slack", {"access_token": "t"}, kind="resources", parent="root", group="", cursor=None
    )
    assert [item["id"] for item in slack["items"]] == ["C1", "G2"]
    assert slack["items"][1]["selectable"] is False
    assert slack["cursor"] is None
    workspaces = resources.list_resources(
        "asana", {"access_token": "t"}, kind="groups", parent="root", group="", cursor=None
    )
    assert workspaces["items"][0]["id"] == "10"
    projects = resources.list_resources(
        "asana", {"access_token": "t"}, kind="resources", parent="root", group="10", cursor=None
    )
    assert projects["items"][0] == {
        "id": "20",
        "name": "Outreach",
        "kind": "project",
        "detail": "Sales",
    }
    assert projects["cursor"] == "abc"
    jira_credentials = {
        "access_token": "t",
        SITES_CREDENTIAL_KEY: [
            {"cloud_id": CLOUD_ID, "url": "https://plant.atlassian.net", "name": "Plant"}
        ],
    }
    sites = resources.list_resources(
        "jira", jira_credentials, kind="groups", parent="root", group="", cursor=None
    )
    assert sites["items"][0]["id"] == "https://plant.atlassian.net"
    jira_projects = resources.list_resources(
        "jira",
        jira_credentials,
        kind="resources",
        parent="root",
        group="https://plant.atlassian.net",
        cursor=None,
    )
    assert jira_projects["items"][0]["id"] == "OPS"
    with pytest.raises(HTTPException, match="Choose a Jira site"):
        resources.list_resources(
            "jira",
            jira_credentials,
            kind="resources",
            parent="root",
            group="https://x",
            cursor=None,
        )


def test_jira_refuses_a_forged_cloud_id() -> None:
    with pytest.raises(ValueError, match="can't reach the chosen Jira site"):
        _jira(
            {
                PROVIDER_SIGN_IN_CREDENTIAL_KEY: True,
                "access_token": "at",
                SITES_CREDENTIAL_KEY: [
                    {"cloud_id": "../../evil", "url": "https://plant.atlassian.net"}
                ],
            }
        )
