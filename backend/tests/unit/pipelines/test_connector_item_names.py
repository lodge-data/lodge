"""Saved ids are named through each provider's own lookup, never browsed."""

import httpx
import pytest

from backend.core.connectors.oauth import item_names as names
from backend.core.connectors.oauth.flow import OAuthFlowError
from backend.core.connectors.oauth.jira_callback import SITES_CREDENTIAL_KEY


@pytest.fixture
def provider(monkeypatch):
    """Answers requests by URL fragment; anything unanswered is a 404."""
    replies: dict[str, object] = {}
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        for fragment, reply in replies.items():
            if fragment in str(request.url):
                body = reply(request) if callable(reply) else reply
                if isinstance(body, int):
                    return httpx.Response(body)
                return httpx.Response(200, json=body)
        return httpx.Response(404)

    real_client = httpx.Client
    monkeypatch.setattr(
        names.httpx,
        "Client",
        lambda **kwargs: real_client(transport=httpx.MockTransport(handle), **kwargs),
    )
    return replies, seen


def test_item_ids_reads_each_providers_field():
    assert names.item_ids("asana", {"project_ids": ["1", 2, ""]}) == {"1", "2"}
    assert names.item_ids("onedrive", {"folder_id": "ABC"}) == {"ABC"}
    assert names.item_ids("github", {"repos": ["a/b"]}) == set()
    assert names.can_name("asana") and not names.can_name("github")


def test_asana_names_projects_with_their_workspace(provider):
    replies, seen = provider
    replies["projects/111"] = {
        "data": {
            "name": "Main Sponsor Board",
            "workspace": {"name": "Acme"},
            "permalink_url": "https://app.asana.com/0/111",
        }
    }
    found = names.item_names("asana", {"access_token": "t"}, {"111", "222", "../x"}, {})
    assert found["111"] == {
        "found": True,
        "name": "Main Sponsor Board",
        "path": ["Acme"],
        "url": "https://app.asana.com/0/111",
    }
    assert found["222"] == {"found": False}
    # An id that is not an Asana id is never sent to Asana.
    assert found["../x"] == {"found": False}
    assert all("x" not in request.url.path for request in seen)
    assert all(request.headers["Authorization"] == "Bearer t" for request in seen)


def test_only_https_links_are_passed_on(provider):
    replies, _ = provider
    replies["projects/5"] = {"data": {"name": "Board", "permalink_url": "javascript:alert(1)"}}
    assert names.item_names("asana", {"access_token": "t"}, {"5"}, {})["5"]["url"] is None


def test_slack_names_come_from_one_paged_list(provider):
    replies, seen = provider

    def channels(request: httpx.Request):
        if request.url.params.get("cursor") == "next":
            return {"ok": True, "channels": [{"id": "C2", "name": "acme-data"}]}
        return {
            "ok": True,
            "channels": [{"id": "C1", "name": "acme-tech"}, {"id": "C9", "name": "other"}],
            "response_metadata": {"next_cursor": "next"},
        }

    replies["conversations.list"] = channels
    found = names.item_names("slack", {"access_token": "t"}, {"C1", "C2", "C3"}, {})
    assert found == {
        "C1": {"found": True, "name": "#acme-tech"},
        "C2": {"found": True, "name": "#acme-data"},
        "C3": {"found": False},
    }
    assert len(seen) == 2
    assert seen[0].url.params["types"] == "public_channel,private_channel"
    assert seen[0].url.params["limit"] == "200"


def test_slack_rejection_does_not_mark_saved_channels_unavailable(provider):
    replies, _ = provider
    replies["conversations.list"] = {"ok": False, "error": "missing_scope"}

    with pytest.raises(OAuthFlowError, match="Slack could not list channels"):
        names.item_names("slack", {"access_token": "t"}, {"C1", "C2"}, {})


def test_jira_needs_the_saved_site(provider):
    replies, _ = provider
    replies["project/ACME"] = {"name": "Acme Internal"}
    credentials = {
        "access_token": "t",
        SITES_CREDENTIAL_KEY: [
            {"url": "https://acme.atlassian.net", "name": "Acme", "cloud_id": "c1"}
        ],
    }
    found = names.item_names(
        "jira", credentials, {"ACME"}, {"site_url": "https://acme.atlassian.net"}
    )
    assert found["ACME"] == {"found": True, "name": "Acme Internal", "path": ["Acme"]}
    assert names.item_names("jira", credentials, {"ACME"}, {})["ACME"] == {"found": False}


def test_google_labels_calendars_and_onedrive_folders(provider):
    replies, _ = provider
    replies["users/me/labels"] = {"labels": [{"id": "Label_1", "name": "Clients"}]}
    replies["calendarList"] = {"items": [{"id": "team@acme.example", "summary": "Team"}]}
    replies["items/F1"] = {"name": "Contracts", "webUrl": "https://od/F1"}
    token = {"access_token": "t"}
    assert names.item_names("gmail", token, {"Label_1"}, {})["Label_1"]["name"] == "Clients"
    assert (
        names.item_names("google_calendar", token, {"team@acme.example"}, {})["team@acme.example"][
            "name"
        ]
        == "Team"
    )
    folder = names.item_names("onedrive", token, {"F1"}, {})["F1"]
    assert folder == {"found": True, "name": "Contracts", "kind": "folder", "url": "https://od/F1"}


def test_airtable_names_bases_from_the_list_the_key_sees(provider):
    replies, seen = provider
    replies["meta/bases"] = {"bases": [{"id": "app1", "name": "Deals"}]}
    found = names.item_names("airtable", {"api_key": "k"}, {"app1", "app2"}, {})
    assert found == {"app1": {"found": True, "name": "Deals"}, "app2": {"found": False}}
    assert seen[0].headers["Authorization"] == "Bearer k"


def test_lookups_are_capped(provider, monkeypatch):
    _, seen = provider
    monkeypatch.setattr(names, "MAX_ITEMS", 3)
    names.item_names("asana", {"access_token": "t"}, {str(n) for n in range(10)}, {})
    assert len(seen) == 3


def test_a_provider_error_is_raised_not_hidden(provider):
    replies, _ = provider
    replies["projects/1"] = 500
    with pytest.raises(httpx.HTTPStatusError):
        names.item_names("asana", {"access_token": "t"}, {"1"}, {})
