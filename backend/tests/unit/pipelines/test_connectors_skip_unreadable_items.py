"""A deleted or unshared Slack channel, Asana project or Jira project is skipped,
recorded by name, and the rest of the connection keeps syncing."""

import json
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit

import pytest

from backend.core.connectors.sources import manufacturing_api
from backend.core.connectors.sources.asana import AsanaSource
from backend.core.connectors.sources.jira import JiraSource
from backend.core.connectors.sources.manufacturing_api import ManufacturingApiError
from backend.core.connectors.sources.skipped_items import (
    SKIPPED_ITEM_WARNING,
    record_skipped_items,
)
from backend.core.connectors.sources.slack import CHANNEL_NAMES_UNAVAILABLE, SlackSource
from backend.modules.activity.attention import _skipped_reason
from backend.tests.unit.pipelines.test_collaboration_connectors import _board, asana_api, asana_org


async def rows(instance, stream=None):
    return [r async for r in instance.records(stream or instance.STREAM_NAME)]


def skipped(instance):
    return [(item.kind, item.item) for item in instance.skipped_items]


# Slack -------------------------------------------------------------------------


def slack(channels):
    return SlackSource(
        {"access_token": "xoxp-fixture"}, {"workspace_id": "T1", "channel_ids": channels}
    )


def slack_fetch(monkeypatch, answers, names=None):
    """Slack answers auth.test, each channel's name by its ``names`` entry (a
    name, or an error payload; channel_not_found when absent), and each
    channel's history by its ``answers`` entry."""

    def fetch(url, **kwargs):
        parts = urlsplit(url)
        if parts.path.endswith("/auth.test"):
            body = json.dumps({"ok": True, "team_id": "T1"}).encode()
            headers = {"x-oauth-scopes": "channels:history"}
            return SimpleNamespace(status=200, body=body, truncated=False, headers=headers)
        channel = parse_qs(parts.query)["channel"][0]
        if parts.path.endswith("/conversations.info"):
            name = (names or {}).get(channel, {"ok": False, "error": "channel_not_found"})
            if isinstance(name, str):
                name = {"ok": True, "channel": {"id": channel, "name": name}}
            body = answer = name
        else:
            answer = answers[channel]
            if isinstance(answer, int):
                return SimpleNamespace(status=answer, body=b"{}", truncated=False, headers={})
            body = answer
        return SimpleNamespace(
            status=200, body=json.dumps(body).encode(), truncated=False, headers={}
        )

    monkeypatch.setattr(manufacturing_api, "is_public_http_url", lambda _: True)
    monkeypatch.setattr(manufacturing_api, "fetch", fetch)


def history(*stamps):
    return {"ok": True, "messages": [{"ts": ts} for ts in stamps]}


@pytest.mark.asyncio
@pytest.mark.parametrize("code", ["channel_not_found", "not_in_channel"])
async def test_slack_skips_a_refused_channel_and_reads_the_others(code, monkeypatch):
    slack_fetch(
        monkeypatch,
        {"C1": history("1.0"), "C2": {"ok": False, "error": code}, "C3": history("3.0")},
    )
    instance = slack(["C1", "C2", "C3"])

    result = await rows(instance)

    assert [(r["_lodge_channel_id"], r["ts"]) for r in result] == [("C1", "1.0"), ("C3", "3.0")]
    assert skipped(instance) == [("Slack channel", "C2")]
    assert "remove the channel from this connection" in next(iter(instance.skipped_items)).reason


@pytest.mark.asyncio
async def test_slack_fails_when_no_channel_can_be_read(monkeypatch):
    refused = {"ok": False, "error": "channel_not_found"}
    slack_fetch(monkeypatch, {"C1": refused, "C2": refused})
    instance = slack(["C1", "C2"])

    with pytest.raises(ManufacturingApiError) as error:
        await rows(instance)

    assert "any of the selected Slack channels (C1, C2)" in str(error.value)
    # Inviting Lodge fixes it, so the connection stays in service and tries again.
    failure = instance.categorize_error(error.value)
    assert (failure.kind, failure.is_terminal) == ("unknown", False)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "answer",
    [{"ok": False, "error": "invalid_auth"}, {"ok": False, "error": "ratelimited"}, 503],
)
async def test_slack_account_and_outage_errors_on_one_channel_still_fail(answer, monkeypatch):
    monkeypatch.setattr(
        "backend.core.connectors.sources.collaboration_api.asyncio.sleep",
        _no_sleep,
    )
    slack_fetch(monkeypatch, {"C1": history("1.0"), "C2": answer})
    instance = slack(["C1", "C2"])

    with pytest.raises(ManufacturingApiError):
        await rows(instance)
    assert len(instance.skipped_items) == 0


async def _no_sleep(_seconds):
    return None


@pytest.mark.asyncio
async def test_slack_records_carry_the_channel_name_slack_gave(monkeypatch):
    slack_fetch(monkeypatch, {"C1": history("1.0")}, names={"C1": "ops"})
    instance = slack(["C1"])

    [row] = await rows(instance)

    assert row["_lodge_channel_id"] == "C1" and row["_lodge_channel_name"] == "ops"
    assert instance.channel_label("C1") == "#ops (C1)"
    assert instance.sync_warnings == []


@pytest.mark.asyncio
async def test_slack_keeps_the_id_and_says_why_when_it_gives_no_name(monkeypatch):
    slack_fetch(monkeypatch, {"C1": history("1.0"), "C2": history("2.0")}, names={"C2": "ops"})
    instance = slack(["C1", "C2"])

    result = await rows(instance)

    assert [(r["_lodge_channel_id"], r["_lodge_channel_name"]) for r in result] == [
        ("C1", None),
        ("C2", "ops"),
    ]
    [warning] = instance.sync_warnings
    assert warning["code"] == CHANNEL_NAMES_UNAVAILABLE
    assert warning["message"] == (
        "Lodge shows Slack channel C1 by ID. "
        "Slack did not give its name because the app cannot see the channel."
    )


@pytest.mark.asyncio
async def test_slack_missing_name_scope_warns_once_and_still_syncs(monkeypatch):
    no_scope = {"ok": False, "error": "missing_scope", "needed": "channels:read"}
    slack_fetch(
        monkeypatch,
        {"C1": history("1.0"), "C2": history("2.0")},
        names={"C1": no_scope, "C2": no_scope},
    )
    instance = slack(["C1", "C2"])

    result = await rows(instance)

    assert [r["ts"] for r in result] == ["1.0", "2.0"]
    assert len(instance.skipped_items) == 0
    [warning] = instance.sync_warnings
    assert warning["message"].startswith(
        "Lodge shows Slack channels C1, C2 by ID. Slack did not give its name. "
        "The Slack app is missing channels:read. In api.slack.com/apps"
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["x" * 81, "ops\u202egnp", "ops\x1b[31m", ""])
async def test_slack_never_shows_a_name_that_is_not_plain_text(name, monkeypatch):
    slack_fetch(monkeypatch, {"C1": history("1.0")}, names={"C1": name})
    instance = slack(["C1"])

    [row] = await rows(instance)

    assert row["_lodge_channel_name"] is None
    assert instance.sync_warnings[0]["message"].endswith("Slack returned no name for it.")


@pytest.mark.asyncio
async def test_slack_skip_names_the_channel(monkeypatch):
    refused = {"ok": False, "error": "not_in_channel"}
    slack_fetch(
        monkeypatch, {"C1": history("1.0"), "C2": refused}, names={"C1": "general", "C2": "ops"}
    )
    instance = slack(["C1", "C2"])

    await rows(instance)

    [item] = instance.skipped_items
    assert (item.item, item.label) == ("C2", "#ops (C2)")
    assert item.message.startswith("Skipped Slack channel #ops (C2). The Slack app is not in")
    assert instance.sync_warnings == []


@pytest.mark.asyncio
async def test_slack_all_unreadable_summary_names_the_channels(monkeypatch):
    refused = {"ok": False, "error": "channel_not_found"}
    slack_fetch(monkeypatch, {"C1": refused, "C2": refused}, names={"C1": "ops"})

    with pytest.raises(ManufacturingApiError, match=r"Slack channels \(#ops \(C1\), C2\)"):
        await rows(slack(["C1", "C2"]))


def test_slack_connection_test_names_the_refused_channel_by_name(monkeypatch):
    slack_fetch(
        monkeypatch,
        {"C1": history(), "C2": {"ok": False, "error": "not_in_channel"}},
        names={"C2": "ops"},
    )

    ok, message = slack(["C1", "C2"]).check_connection()

    assert ok is False
    assert message.startswith("Slack channel #ops (C2): The Slack app is not in this channel.")


def test_slack_connection_test_passes_when_slack_gives_no_names(monkeypatch):
    no_scope = {"ok": False, "error": "missing_scope", "needed": "groups:read"}
    slack_fetch(monkeypatch, {"C1": history()}, names={"C1": no_scope})

    assert slack(["C1"]).check_connection() == (True, None)


def test_slack_connection_test_names_the_refused_channel(monkeypatch):
    slack_fetch(monkeypatch, {"C1": history(), "C2": {"ok": False, "error": "not_in_channel"}})

    ok, message = slack(["C1", "C2"]).check_connection()

    assert ok is False
    assert message.startswith("Slack channel C2: The Slack app is not in this channel.")


# Asana -------------------------------------------------------------------------


def _refuse(status):
    def answer(_query):
        raise ManufacturingApiError(f"API returned HTTP {status}", status=status)

    return answer


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [403, 404])
async def test_asana_skips_an_unreadable_board_and_reads_the_others(status):
    instance = AsanaSource({"access_token": "fixture"}, {"project_ids": ["2", "1"]})
    instance.api.get = asana_api(_board(2, {"/projects/2/tasks": _refuse(status)}))

    result = await rows(instance)

    assert sorted(r["gid"] for r in result) == ["10", "11"]
    assert skipped(instance) == [("Asana project", "2")]


@pytest.mark.asyncio
async def test_asana_users_stream_skips_an_unreadable_board():
    routes = asana_org()
    routes["/projects/2"] = _refuse(404)
    instance = AsanaSource({"access_token": "fixture"}, {"project_ids": ["1", "2"]})
    instance.api.get = asana_api(routes)

    users = await rows(instance, instance.USERS_STREAM)

    assert {user["gid"] for user in users} >= {"7", "8"}
    assert all(user["board_gids"] in ([], ["1"]) for user in users)
    assert skipped(instance) == [("Asana project", "2")]


@pytest.mark.asyncio
async def test_asana_fails_when_no_board_can_be_read():
    instance = AsanaSource({"access_token": "fixture"}, {"project_ids": ["1", "2"]})
    instance.api.get = asana_api({"/projects/1": _refuse(404), "/projects/2": _refuse(404)})

    with pytest.raises(ManufacturingApiError, match=r"Asana projects \(1, 2\)") as error:
        await rows(instance, instance.USERS_STREAM)

    assert instance.categorize_error(error.value).kind == "folder_not_found"


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [401, 429, 500])
async def test_asana_account_and_outage_errors_on_a_board_still_fail(status, monkeypatch):
    monkeypatch.setattr(
        "backend.core.connectors.sources.collaboration_api.asyncio.sleep", _no_sleep
    )
    instance = AsanaSource({"access_token": "fixture"}, {"project_ids": ["2", "1"]})
    instance.api.get = asana_api(_board(2, {"/projects/2/tasks": _refuse(status)}))

    with pytest.raises(ManufacturingApiError):
        await rows(instance)
    assert len(instance.skipped_items) == 0


# Jira --------------------------------------------------------------------------


def jira(keys):
    return JiraSource(
        {"email": "fixture@example.invalid", "api_token": "fixture"},
        {"site_url": "https://fixture.atlassian.net", "project_keys": keys},
    )


def jira_api(projects, issues):
    """Jira answering project reads from ``projects`` and one page of ``issues``."""
    searches = []

    def get(url):
        parts = urlsplit(url)
        if "/project/" in parts.path:
            answer = projects[parts.path.rsplit("/", 1)[1]]
            if isinstance(answer, int):
                raise ManufacturingApiError(f"API returned HTTP {answer}", status=answer)
            return answer
        if parts.path.endswith("/search/jql"):
            searches.append(parse_qs(parts.query)["jql"][0])
            return {"issues": issues, "isLast": True}
        return {"comments": [], "startAt": 0, "total": 0}

    return Mock(side_effect=get), searches


def issue(issue_id, project):
    return {"id": issue_id, "fields": {"project": {"key": project}}}


@pytest.mark.asyncio
@pytest.mark.parametrize("refusal", [403, 404])
async def test_jira_skips_an_unreadable_project_and_searches_the_others(refusal):
    instance = jira(["OPS", "GONE"])
    instance.api.get, searches = jira_api(
        {"OPS": {"key": "OPS"}, "GONE": refusal}, [issue("1", "OPS")]
    )

    result = await rows(instance)

    assert [r["id"] for r in result] == ["1"]
    assert searches == ['project IN ("OPS") ORDER BY id ASC']
    assert skipped(instance) == [("Jira project", "GONE")]


@pytest.mark.asyncio
async def test_jira_names_the_new_key_of_a_renamed_project():
    instance = jira(["OPS", "OLD"])
    instance.api.get, _ = jira_api({"OPS": {"key": "OPS"}, "OLD": {"key": "NEW"}}, [])

    await rows(instance)

    [renamed] = instance.skipped_items
    assert renamed.item == "OLD"
    assert "Replace OLD with NEW" in renamed.reason


@pytest.mark.asyncio
async def test_jira_fails_when_no_project_can_be_read():
    instance = jira(["A", "B"])
    instance.api.get, searches = jira_api({"A": 404, "B": 403}, [])

    with pytest.raises(ManufacturingApiError, match=r"Jira projects \(A, B\)") as error:
        await rows(instance)

    assert searches == []
    assert instance.categorize_error(error.value).kind == "permission_drift"


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [401, 500])
async def test_jira_account_and_outage_errors_on_a_project_still_fail(status):
    instance = jira(["OPS", "GONE"])
    instance.api.get, _ = jira_api({"OPS": {"key": "OPS"}, "GONE": status}, [])

    with pytest.raises(ManufacturingApiError):
        await rows(instance)
    assert len(instance.skipped_items) == 0


def test_jira_connection_test_names_the_unreadable_project():
    instance = jira(["OPS", "GONE"])
    get, _ = jira_api({"OPS": {"key": "OPS"}, "GONE": 404}, [])
    instance.api.get = Mock(side_effect=lambda url: {} if url.endswith("/myself") else get(url))

    ok, message = instance.check_connection()

    assert ok is False and message.startswith("Jira project GONE: Jira says it does not exist")


# Recording ---------------------------------------------------------------------


def test_skipped_items_reach_the_summary_after_the_source_warnings():
    instance = slack(["C1", "C2"])
    instance.skipped_items.add("Slack channel", "C2", "Invite the app back.")
    instance.skipped_items.add("Slack channel", "C2", "Recorded once.")
    details = {"warnings": [{"code": "earlier", "message": "kept"}]}

    record_skipped_items(instance, details)

    assert details["skipped_items"] == [
        {"kind": "Slack channel", "item": "C2", "reason": "Invite the app back."}
    ]
    assert details["warnings"] == [
        {"code": "earlier", "message": "kept"},
        {"code": SKIPPED_ITEM_WARNING, "message": "Skipped Slack channel C2. Invite the app back."},
    ]


def test_a_labelled_skip_keeps_its_id_and_shows_its_label():
    instance = slack(["C2"])
    instance.skipped_items.add("Slack channel", "C2", "Invite the app.", label="#ops (C2)")
    instance.skipped_items.add("Slack channel", "C2", "Recorded once.")
    details: dict = {}

    record_skipped_items(instance, details)

    assert details["skipped_items"] == [
        {"kind": "Slack channel", "item": "C2", "reason": "Invite the app.", "label": "#ops (C2)"}
    ]
    assert details["warnings"][0]["message"] == "Skipped Slack channel #ops (C2). Invite the app."
    assert "C2" in instance.skipped_items
    assert _skipped_reason(details["skipped_items"]) == (
        "The last sync skipped Slack channel #ops (C2). Invite the app."
    )


def test_a_sync_that_skipped_nothing_adds_nothing():
    details: dict = {}

    record_skipped_items(slack(["C1"]), details)

    assert details == {}
