"""Provider-shaped pagination, complete discussions, safety, and cancellation."""

import json
import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit

import pytest

from backend.core.connectors.runtime import SyncCancelledError
from backend.core.connectors.sources import SourceRegistry, manufacturing_api
from backend.core.connectors.sources.asana import AsanaSource
from backend.core.connectors.sources.base import SyncMode
from backend.core.connectors.sources.jira import JiraSource
from backend.core.connectors.sources.manufacturing_api import ManufacturingApiError
from backend.core.connectors.sources.slack import SlackSource


def source(kind):
    if kind == "jira":
        return JiraSource(
            {"email": "fixture@example.invalid", "api_token": "fixture"},
            {"site_url": "https://fixture.atlassian.net", "project_keys": ["TEST"]},
        )
    if kind == "asana":
        return AsanaSource({"access_token": "fixture"}, {"project_ids": ["1"]})
    return SlackSource(
        {"access_token": "xoxp-fixture"}, {"workspace_id": "T1", "channel_ids": ["C1"]}
    )


async def rows(instance):
    return [r async for r in instance.records(instance.STREAM_NAME)]


@pytest.mark.asyncio
async def test_jira_enhanced_search_and_complete_comments():
    instance = source("jira")
    instance.api.get = Mock(
        side_effect=[
            {"key": "TEST"},
            {
                "issues": [{"id": "1", "key": "TEST-1", "fields": {"project": {"key": "TEST"}}}],
                "nextPageToken": "next",
            },
            {"comments": [{"id": "10", "body": {"text": "x" * 10000}}], "startAt": 0, "total": 2},
            {"comments": [{"id": "11"}], "startAt": 1, "total": 2},
            {"issues": [], "isLast": True},
        ]
    )
    result = await rows(instance)
    assert len(result[0]["_lodge_comments"]) == 2
    assert len(result[0]["_lodge_comments"][0]["body"]["text"]) == 10000
    urls = [c.args[0] for c in instance.api.get.call_args_list]
    assert parse_qs(urlsplit(urls[-1]).query)["nextPageToken"] == ["next"]
    assert "/search/jql?" in urls[1]


@pytest.mark.asyncio
async def test_jira_rejects_foreign_projects_and_repeated_tokens():
    instance = source("jira")
    instance.api.get = Mock(
        side_effect=[
            {"key": "TEST"},
            {"issues": [{"id": "1", "fields": {"project": {"key": "OTHER"}}}]},
        ]
    )
    with pytest.raises(ManufacturingApiError, match="outside"):
        await rows(instance)
    instance.api.get = Mock(
        side_effect=[
            {"key": "TEST"},
            {"issues": [], "nextPageToken": "repeat"},
            {"issues": [], "nextPageToken": "repeat"},
        ]
    )
    with pytest.raises(ManufacturingApiError, match="repeated"):
        await rows(instance)


@pytest.mark.asyncio
async def test_asana_paging_completed_tasks_stories_subtasks_and_multihoming():
    instance = source("asana")

    def listing(query):
        if query.get("offset") == ["second"]:
            return {"data": [{"gid": "11"}], "next_page": None}
        return {
            "data": [{"gid": "10"}],
            "next_page": {"offset": "second", "uri": "https://evil.invalid"},
        }

    instance.api.get = asana_api(
        {
            "/projects/1/tasks": listing,
            "/tasks/10": {"data": {"gid": "10", "completed": True, "notes": "complete"}},
            "/tasks/10/stories": {"data": [{"gid": "100", "text": "comment"}], "next_page": None},
            "/tasks/10/subtasks": {"data": [{"gid": "11"}], "next_page": None},
            "/tasks/11": {"data": {"gid": "11", "parent": {"gid": "10"}}},
            "/tasks/11/stories": {"data": [], "next_page": None},
            "/tasks/11/subtasks": {"data": [], "next_page": None},
        }
    )
    result = {r["gid"]: r async for r in instance.records(instance.STREAM_NAME)}
    assert sorted(result) == ["10", "11"]
    assert result["10"]["_lodge_stories"][0]["text"] == "comment"
    urls = [c.args[0] for c in instance.api.get.call_args_list]
    assert "completed_since=" in urls[0]
    assert any("offset=second" in url for url in urls)
    assert sum(urlsplit(url).path == "/api/1.0/tasks/11" for url in urls) == 1
    assert all(url.startswith("https://app.asana.com/api/1.0/") for url in urls)


def _board(count: int, extra: dict | None = None) -> dict:
    routes = {
        "/projects/1/tasks": {
            "data": [{"gid": str(g)} for g in range(10, 10 + count)],
            "next_page": None,
        }
    }
    for gid in range(10, 10 + count):
        routes[f"/tasks/{gid}"] = {"data": {"gid": str(gid)}}
        routes[f"/tasks/{gid}/stories"] = {"data": [], "next_page": None}
        routes[f"/tasks/{gid}/subtasks"] = {"data": [], "next_page": None}
    routes.update(extra or {})
    return routes


@pytest.mark.asyncio
async def test_asana_reads_tasks_concurrently_within_the_limit():
    instance = source("asana")
    routes = _board(12)
    in_flight = 0
    peak = 0
    lock = threading.Lock()
    answer = asana_api(routes).side_effect

    def get(url):
        nonlocal in_flight, peak
        with lock:
            in_flight += 1
            peak = max(peak, in_flight)
        time.sleep(0.02)
        try:
            return answer(url)
        finally:
            with lock:
                in_flight -= 1

    instance.api.get = Mock(side_effect=get)
    result = await rows(instance)
    assert sorted(r["gid"] for r in result) == [str(g) for g in range(10, 22)]
    assert 1 < peak <= instance.TASK_CONCURRENCY


@pytest.mark.asyncio
async def test_asana_task_read_error_surfaces_as_itself():
    instance = source("asana")

    def failing(_query):
        raise ManufacturingApiError("API returned HTTP 500", status=500)

    instance.api.get = asana_api(_board(6, {"/tasks/13": failing}))
    with pytest.raises(ManufacturingApiError, match="500"):
        await rows(instance)


def _not_found(_query):
    raise ManufacturingApiError("API returned HTTP 404", status=404)


@pytest.mark.asyncio
@pytest.mark.parametrize("gone", ["/tasks/13", "/tasks/13/stories", "/tasks/13/subtasks"])
async def test_asana_task_deleted_after_listing_is_skipped_and_reported(gone):
    instance = source("asana")
    board = _board(6)

    def deleted_now(query):
        # The task is deleted at this read: it and everything under it 404 from here on.
        board["/tasks/13"] = _not_found
        return _not_found(query)

    board[gone] = deleted_now
    instance.api.get = asana_api(board)
    result = await rows(instance)

    assert sorted(r["gid"] for r in result) == ["10", "11", "12", "14", "15"]
    details = instance.finalize_sync(
        session_factory=None, connector=None, processed_document_ids=[]
    )
    assert details["warnings"] == [
        {
            "code": "asana_tasks_deleted_during_sync",
            "message": (
                "1 Asana task was deleted while Lodge read the board, so Lodge skipped it. "
                "Task IDs: 13."
            ),
        }
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("missing", ["/tasks/13/stories", "/tasks/13/subtasks"])
async def test_asana_404_under_a_task_that_still_exists_fails_the_sync(missing):
    instance = source("asana")
    instance.api.get = asana_api(_board(6, {missing: _not_found}))
    with pytest.raises(ManufacturingApiError, match="404"):
        await rows(instance)


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [403, 404])
async def test_asana_with_no_readable_board_names_the_board_and_fails(status):
    instance = source("asana")

    def unreadable(_query):
        raise ManufacturingApiError(f"API returned HTTP {status}", status=status)

    instance.api.get = asana_api({"/projects/1/tasks": unreadable})
    with pytest.raises(ManufacturingApiError) as error:
        await rows(instance)

    assert str(error.value).startswith(
        "Lodge could not read any of the selected Asana projects (1)."
    )
    expected = "folder_not_found" if status == 404 else "permission_drift"
    assert instance.categorize_error(error.value).kind == expected


@pytest.mark.asyncio
async def test_asana_missing_or_repeated_continuation_fails():
    instance = source("asana")
    for payloads in [
        [{"data": []}],
        [
            {"data": [], "next_page": {"offset": "same"}},
            {"data": [], "next_page": {"offset": "same"}},
        ],
    ]:
        instance.api.get = Mock(side_effect=payloads)
        with pytest.raises(ManufacturingApiError, match="pagination"):
            await rows(instance)


@pytest.mark.asyncio
async def test_slack_history_and_replies_keep_timestamp_precision_and_deduplicate():
    instance = source("slack")
    root = {"ts": "1790000000.000001", "text": "root", "reply_count": 2}
    reply = {"ts": "1790000000.000002", "text": "reply", "thread_ts": root["ts"]}
    instance.api.get = Mock(
        side_effect=[
            {"team_id": "T1"},
            {"channel": {"id": "C1", "name": "ops"}},
            {"messages": [root], "has_more": True, "response_metadata": {"next_cursor": "history"}},
            {"messages": [root, reply], "response_metadata": {"next_cursor": "thread"}},
            {"messages": [{"ts": "1790000000.000003", "text": "last"}]},
            {"messages": [reply]},
        ]
    )
    result = await rows(instance)
    assert [r["ts"] for r in result] == [root["ts"], reply["ts"], "1790000000.000003"]
    assert all(r["_lodge_channel_id"] == "C1" for r in result)
    assert all(r["_lodge_channel_name"] == "ops" for r in result)
    assert "cursor=thread" in instance.api.get.call_args_list[4].args[0]
    assert "cursor=history" in instance.api.get.call_args_list[5].args[0]


@pytest.mark.asyncio
async def test_slack_missing_cursor_fails():
    instance = source("slack")
    instance.api.get = Mock(
        side_effect=[
            {"team_id": "T1"},
            {"channel": {"id": "C1", "name": "ops"}},
            {"messages": [], "has_more": True},
        ]
    )
    with pytest.raises(ManufacturingApiError, match="cursor"):
        await rows(instance)


@pytest.mark.parametrize("kind", ["jira", "asana", "slack"])
def test_registry_specs_secret_masks_and_scope(kind):
    instance = source(kind)
    assert SourceRegistry.get(kind) is type(instance)
    # People sign in with the provider; the key form stays for organizations
    # that have not set up that sign-in.
    assert instance.spec().supports_oauth is True
    assert instance.spec().api_key_alternative is True
    assert instance.SCOPE_FIELDS
    for name, field in instance.spec().credentials_schema["properties"].items():
        if name != "email":
            assert field["x-lodge-secret"]
    assert "fixture" not in repr(instance)
    assert instance.predict_table_names({}) == [
        instance.spec().display_name + " " + stream for stream in instance.stream_names
    ]


@pytest.mark.parametrize("kind", ["jira", "asana", "slack"])
def test_transport_guards_redirects_secrets_and_oversized_responses(kind, monkeypatch):
    instance = source(kind)
    monkeypatch.setattr(manufacturing_api, "is_public_http_url", lambda _: True)
    assert not instance.api.authorizes("https://evil.invalid/steal")
    assert not instance.api.authorizes(instance.api.endpoint.replace("https:", "http:") + "/test")
    assert not instance.api.authorizes(instance.api.endpoint + "-evil/test")
    requests = []

    def fetch(url, **kwargs):
        requests.append(kwargs)
        return SimpleNamespace(status=302, body=b"fixture-secret", truncated=False, headers={})

    monkeypatch.setattr(manufacturing_api, "fetch", fetch)
    with pytest.raises(ManufacturingApiError) as error:
        instance.api.get(instance.api.endpoint + "/test")
    assert "fixture-secret" not in str(error.value)
    assert requests[0]["max_redirects"] == 0
    monkeypatch.setattr(
        manufacturing_api,
        "fetch",
        lambda *a, **k: SimpleNamespace(status=200, body=b"{}", truncated=True, headers={}),
    )
    with pytest.raises(ManufacturingApiError, match="truncated"):
        instance.api.get(instance.api.endpoint + "/test")


@pytest.mark.parametrize(
    "code,status",
    [
        ("invalid_auth", 401),
        ("missing_scope", 403),
        ("ratelimited", 429),
        ("internal_error", 503),
        ("secret-value", 400),
    ],
)
def test_slack_http_200_errors_are_failures(code, status, monkeypatch):
    instance = source("slack")
    monkeypatch.setattr(
        manufacturing_api,
        "fetch",
        lambda *a, **k: SimpleNamespace(
            status=200,
            body=json.dumps({"ok": False, "error": code}).encode(),
            truncated=False,
            headers={},
        ),
    )
    with pytest.raises(ManufacturingApiError) as error:
        instance.api.get(instance.api.endpoint + "/auth.test")
    assert error.value.status == status
    assert code not in str(error.value)


@pytest.mark.asyncio
async def test_rate_limit_wait_reports_progress_and_observes_cancellation(monkeypatch):
    instance = source("asana")
    instance.api.get = Mock(
        side_effect=[ManufacturingApiError("limited", status=429, retry_after=2), {"data": []}]
    )
    progress = Mock()
    instance.set_progress_reporter(progress)

    async def sleep(seconds):
        instance.set_cancel_checker(lambda: True)

    monkeypatch.setattr("backend.core.connectors.sources.collaboration_api.asyncio.sleep", sleep)
    with pytest.raises(SyncCancelledError):
        await instance.get(instance.api.endpoint)
    assert instance.api.get.call_count == 1
    assert progress.call_args.args[0]["phase"] == "rate_limited"


@pytest.mark.asyncio
async def test_stream_preserves_full_payload_and_upsert_identity(monkeypatch):
    instance = source("slack")
    instance.api.get = Mock(
        side_effect=[
            {"team_id": "T1"},
            {"channel": {"id": "C1", "name": "ops"}},
            {
                "messages": [
                    {"ts": "1.000001", "text": "x" * 10000, "blocks": [{"type": "section"}]}
                ]
            },
        ]
    )
    commit = Mock(return_value={"id": "table", "rows": 1})
    monkeypatch.setattr(manufacturing_api, "commit_tabular_table", commit)
    instance.bind_runtime(session_factory=Mock(), connector=SimpleNamespace(id="connector"))
    result = [r async for r in instance.streams()[0].read_records(SyncMode.INCREMENTAL)]
    saved = commit.call_args.kwargs["rows"][0]
    assert len(saved["text"]) == 10000
    assert json.loads(saved["_lodge_source_json"])["blocks"] == [{"type": "section"}]
    assert commit.call_args.kwargs["key_columns"] == ["_lodge_channel_id", "ts"]
    assert result[0].data["source_record"] == saved


@pytest.mark.parametrize(
    "cls,credentials,config",
    [
        (
            JiraSource,
            {"email": "fixture", "api_token": "fixture"},
            {"site_url": "https://evil.invalid", "project_keys": ["TEST"]},
        ),
        (
            JiraSource,
            {"email": "fixture", "api_token": "fixture"},
            {
                "site_url": "https://fixture.atlassian.net",
                "project_keys": ["TEST) OR project=OTHER"],
            },
        ),
        (AsanaSource, {"access_token": "fixture"}, {"project_ids": ["1/../2"]}),
        (AsanaSource, {"access_token": "fixture"}, {"project_ids": ["1", "1"]}),
        (
            SlackSource,
            {"access_token": "xapp-fixture"},
            {"workspace_id": "T1", "channel_ids": ["C1"]},
        ),
        (
            SlackSource,
            {"access_token": "xoxp-fixture\r\nBad"},
            {"workspace_id": "T1", "channel_ids": ["C1"]},
        ),
    ],
)
def test_invalid_scopes_and_credentials_fail_before_http(cls, credentials, config):
    with pytest.raises(ValueError):
        cls(credentials, config)


@pytest.mark.asyncio
async def test_slack_rejects_another_workspace_before_history():
    instance = source("slack")
    instance.api.get = Mock(return_value={"team_id": "TOTHER"})
    with pytest.raises(ManufacturingApiError, match="workspace"):
        await rows(instance)
    assert instance.api.get.call_count == 1


@pytest.mark.asyncio
async def test_rate_limit_retry_succeeds_and_exhaustion_stays_rate_limited():
    instance = source("asana")
    limited = ManufacturingApiError("limited", status=429, retry_after=0)
    instance.api.get = Mock(side_effect=[limited, {"data": []}])
    assert await instance.get(instance.api.endpoint) == {"data": []}
    instance.api.get = Mock(side_effect=limited)
    with pytest.raises(ManufacturingApiError) as error:
        await instance.get(instance.api.endpoint)
    assert instance.api.get.call_count == 6
    assert instance.categorize_error(error.value).kind == "rate_limited"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "keys,expected",
    [
        (["AND"], 'project IN ("AND") ORDER BY id ASC'),
        (["TEST", "ORDER"], 'project IN ("TEST","ORDER") ORDER BY id ASC'),
        (["TEST"], 'project IN ("TEST") ORDER BY id ASC'),
    ],
)
async def test_jira_reads_quote_project_keys_in_the_actual_search_request(keys, expected):
    instance = JiraSource(
        {"email": "fixture@example.invalid", "api_token": "fixture"},
        {"site_url": "https://fixture.atlassian.net", "project_keys": keys},
    )
    instance.api.get = Mock(
        side_effect=[
            *({"key": key} for key in keys),
            {"issues": [], "isLast": True},
        ]
    )
    assert await rows(instance) == []
    url = instance.api.get.call_args.args[0]
    assert parse_qs(urlsplit(url).query)["jql"] == [expected]


def _slack_fetch(monkeypatch, *, scopes: str, body: bytes = b'{"ok": true, "team_id": "T1"}'):
    calls = []

    def fetch(url, **kwargs):
        calls.append(url)
        if url.endswith("/auth.test"):
            return SimpleNamespace(
                status=200, body=body, truncated=False, headers={"x-oauth-scopes": scopes}
            )
        return SimpleNamespace(
            status=200, body=b'{"ok": true, "messages": []}', truncated=False, headers={}
        )

    monkeypatch.setattr(manufacturing_api, "is_public_http_url", lambda _: True)
    monkeypatch.setattr(manufacturing_api, "fetch", fetch)
    return calls


def test_slack_connection_test_names_each_missing_bot_scope_and_the_fix(monkeypatch):
    bot = SlackSource(
        {"access_token": "xoxb-fixture"}, {"workspace_id": "T1", "channel_ids": ["C1", "G2"]}
    )
    calls = _slack_fetch(monkeypatch, scopes="channels:history,users:read,im:write")

    ok, message = bot.check_connection()

    assert ok is False
    assert "chat:write (to post and edit messages)" in message
    assert "groups:history (to read private channels)" in message
    assert "users:read.email" in message and "mpim:write" in message
    assert "users:read (" not in message
    assert "OAuth & Permissions" in message and "Reinstall to Workspace" in message
    assert len(calls) == 1


def test_slack_connection_test_passes_with_every_scope(monkeypatch):
    bot = SlackSource(
        {"access_token": "xoxb-fixture"}, {"workspace_id": "T1", "channel_ids": ["C1"]}
    )
    _slack_fetch(
        monkeypatch,
        scopes="channels:history,chat:write,im:write,mpim:write,users:read,users:read.email",
    )

    assert bot.check_connection() == (True, None)


def test_slack_user_tokens_only_need_read_scopes(monkeypatch):
    _slack_fetch(monkeypatch, scopes="channels:history")

    assert source("slack").check_connection() == (True, None)


@pytest.mark.parametrize(
    ("code", "fix"),
    [
        ("invalid_auth", "Paste the current Bot User OAuth Token"),
        ("not_in_channel", "/invite @"),
        ("channel_not_found", "Invite the app to the channel"),
    ],
)
def test_slack_errors_say_how_to_fix_them(code, fix, monkeypatch):
    _slack_fetch(monkeypatch, scopes="", body=('{"ok": false, "error": "%s"}' % code).encode())

    ok, message = source("slack").check_connection()

    assert ok is False and fix in message


def test_slack_token_format_error_says_where_to_find_the_token():
    with pytest.raises(ValueError, match="OAuth & Permissions page. It starts with xoxb-"):
        SlackSource({"access_token": "not-a-token"}, {"workspace_id": "T1", "channel_ids": ["C1"]})


@pytest.mark.parametrize(
    ("status", "fix"),
    [(401, "app.asana.com/0/my-apps"), (404, "cannot open Asana project 1"), (403, "member")],
)
def test_asana_connection_test_says_how_to_fix_access(status, fix):
    instance = source("asana")
    instance.api.get = Mock(side_effect=ManufacturingApiError("API returned HTTP", status=status))

    ok, message = instance.check_connection()

    assert ok is False and fix in message


@pytest.mark.asyncio
async def test_asana_tasks_carry_assignee_email_and_read_users_once():
    instance = source("asana")
    routes = _board(
        6,
        {
            "/projects/1": {"data": {"workspace": {"gid": "900"}}},
            "/workspaces/900/users": {
                "data": [{"gid": "7", "name": "Will Example", "email": "will@example.invalid"}],
                "next_page": None,
            },
        },
    )
    for gid in range(10, 16):
        routes[f"/tasks/{gid}"] = {"data": {"gid": str(gid), "assignee": {"gid": "7"}}}
    instance.api.get = asana_api(routes)
    result = await rows(instance)
    assert [r["_lodge_assignee_email"] for r in result] == ["will@example.invalid"] * 6
    urls = [c.args[0] for c in instance.api.get.call_args_list]
    assert sum("/workspaces/900/users" in url for url in urls) == 1
    assert sum(urlsplit(url).path == "/api/1.0/projects/1" for url in urls) == 1
    assert "opt_fields=gid%2Cname%2Cemail" in next(u for u in urls if "/users" in u)


@pytest.mark.asyncio
async def test_asana_unassigned_tasks_make_no_user_reads():
    instance = source("asana")
    routes = _board(1)
    routes["/tasks/10"] = {"data": {"gid": "10", "assignee": None}}
    instance.api.get = asana_api(routes)
    result = await rows(instance)
    assert result[0]["_lodge_assignee_email"] is None
    assert not any("/users" in c.args[0] for c in instance.api.get.call_args_list)


def asana_api(routes, *, denied=()):
    """A fake Asana that answers each read by its path under /api/1.0.

    A route is a payload or a function of the query. Reads under a ``denied``
    path prefix answer 403, as Asana does for a scope the login never granted.
    """

    def get(url):
        parts = urlsplit(url)
        assert parts.netloc == "app.asana.com" and parts.path.startswith("/api/1.0/")
        path = parts.path.removeprefix("/api/1.0")
        if any(path.startswith(prefix) for prefix in denied):
            raise ManufacturingApiError("API returned HTTP 403", status=403)
        route = routes[path]
        return route(parse_qs(parts.query)) if callable(route) else route

    return Mock(side_effect=get)


def asana_org(*, members=("7", "8"), memberships=None, users=None):
    """One project (1) in organization 900 with an Engineering and a Sales team."""
    memberships = memberships or {
        "50": [
            {"user": {"gid": "7"}, "is_admin": True, "is_guest": False},
            {"user": {"gid": "8"}, "is_admin": False, "is_guest": False},
        ],
        "51": [
            {"user": {"gid": "7"}, "is_admin": False, "is_limited_access": True},
            {"user": {"gid": "9"}, "is_admin": False, "is_guest": True},
        ],
    }
    routes = {
        "/projects/1": {
            "data": {
                "gid": "1",
                "name": "Launch board",
                "workspace": {"gid": "900"},
                "members": [{"gid": gid, "name": gid} for gid in members],
            }
        },
        "/workspaces/900": {"data": {"gid": "900", "is_organization": True}},
        "/workspaces/900/users": {
            "data": users
            or [
                {"gid": "7", "name": "Ada", "email": "ada@example.invalid"},
                {"gid": "8", "name": "Bo", "email": "bo@example.invalid"},
                {"gid": "9", "name": "Cy", "email": "cy@example.invalid"},
            ]
        },
        "/workspaces/900/teams": {
            "data": [
                {
                    "gid": "50",
                    "name": "Engineering",
                    "description": "Builds it",
                    "permalink_url": "https://app.asana.com/0/team/50",
                },
                {"gid": "51", "name": "Sales", "description": "", "permalink_url": None},
            ],
            "next_page": None,
        },
    }
    for team, rows in memberships.items():
        routes[f"/teams/{team}/team_memberships"] = {"data": rows, "next_page": None}
    return routes


async def asana_users(instance):
    return {u["gid"]: u async for u in instance.records(instance.USERS_STREAM)}


@pytest.mark.asyncio
async def test_asana_users_carry_team_roles_and_boards():
    instance = source("asana")
    instance.api.get = asana_api(asana_org())

    users = await asana_users(instance)

    assert users["7"]["teams"] == [
        {"gid": "50", "name": "Engineering", "role": "admin"},
        {"gid": "51", "name": "Sales", "role": "limited"},
    ]
    assert users["7"]["team_gids"] == ["50", "51"]
    assert users["8"]["teams"] == [{"gid": "50", "name": "Engineering", "role": "member"}]
    assert users["9"]["teams"] == [{"gid": "51", "name": "Sales", "role": "guest"}]
    assert (users["7"]["boards"], users["7"]["board_gids"]) == (["Launch board"], ["1"])
    assert (users["9"]["boards"], users["9"]["board_gids"]) == ([], [])
    assert users["7"]["_lodge_workspace_gid"] == "900"
    assert instance.sync_warnings == []
    urls = [c.args[0] for c in instance.api.get.call_args_list]
    # Teams are listed once per workspace and memberships once per team;
    # nothing is read per person.
    assert sum("/workspaces/900/teams" in url for url in urls) == 1
    assert sum("/team_memberships" in url for url in urls) == 2
    assert not any("/users/" in url for url in urls)
    memberships = parse_qs(urlsplit(next(u for u in urls if "/teams/50/" in u)).query)
    assert memberships["opt_fields"] == ["user,is_admin,is_guest,is_limited_access"]
    project = parse_qs(urlsplit(next(u for u in urls if "/projects/1" in u)).query)
    assert project["opt_fields"] == ["name,workspace,members.name"]


def test_asana_admin_outranks_guest_and_limited_access():
    from backend.core.connectors.sources.asana import _team_role

    assert _team_role({"is_admin": True, "is_guest": True, "is_limited_access": True}) == "admin"
    assert _team_role({"is_admin": False, "is_guest": True, "is_limited_access": True}) == "guest"
    assert _team_role({"is_limited_access": True}) == "limited"
    assert _team_role({"is_admin": False, "is_guest": False}) == "member"


@pytest.mark.asyncio
async def test_asana_removed_memberships_disappear_from_the_rewritten_user_row():
    first = source("asana")
    first.api.get = asana_api(asana_org())
    before = await asana_users(first)
    assert before["8"]["team_gids"] == ["50"] and before["8"]["board_gids"] == ["1"]

    # Bo left the Engineering team and the board between syncs.
    later = source("asana")
    later.api.get = asana_api(
        asana_org(
            members=("7",),
            memberships={
                "50": [{"user": {"gid": "7"}, "is_admin": True}],
                "51": [{"user": {"gid": "9"}, "is_guest": True}],
            },
        )
    )
    after = await asana_users(later)

    assert after["8"]["teams"] == [] and after["8"]["team_gids"] == []
    assert after["8"]["boards"] == [] and after["8"]["board_gids"] == []
    assert after["7"]["team_gids"] == ["50"]
    # The user row is still keyed by gid, so the next upsert overwrites it.
    assert later.keys(later.USERS_STREAM) == ["gid"]


@pytest.mark.asyncio
async def test_asana_teams_table_lists_each_workspace_team():
    instance = source("asana")
    instance.api.get = asana_api(asana_org())

    teams = [t async for t in instance.records(instance.TEAMS_STREAM)]

    assert [(t["gid"], t["name"], t["_lodge_workspace_gid"]) for t in teams] == [
        ("50", "Engineering", "900"),
        ("51", "Sales", "900"),
    ]
    assert teams[0]["permalink_url"] == "https://app.asana.com/0/team/50"
    assert teams[0]["description"] == "Builds it"
    assert instance.keys(instance.TEAMS_STREAM) == ["gid"]
    assert instance.source_path(instance.TEAMS_STREAM).endswith("/teams")
    assert len({instance.source_path(name) for name in instance.stream_names}) == 3
    url = next(c.args[0] for c in instance.api.get.call_args_list if "/900/teams" in c.args[0])
    assert parse_qs(urlsplit(url).query)["opt_fields"] == ["name,description,permalink_url"]


@pytest.mark.asyncio
async def test_asana_plain_workspace_has_no_teams_to_read():
    routes = asana_org()
    routes["/workspaces/900"] = {"data": {"gid": "900", "is_organization": False}}
    instance = source("asana")
    instance.api.get = asana_api(routes, denied=("/workspaces/900/teams", "/teams/"))

    users = await asana_users(instance)
    teams = [t async for t in instance.records(instance.TEAMS_STREAM)]

    assert users["7"]["teams"] == [] and teams == []
    assert instance.sync_warnings == []


@pytest.mark.asyncio
@pytest.mark.parametrize("denied", ["/workspaces/900/teams", "/teams/"])
async def test_asana_login_without_team_scopes_still_syncs_and_asks_to_reconnect(denied):
    routes = asana_org()
    routes.update(
        {
            "/projects/1/tasks": {"data": [{"gid": "10"}], "next_page": None},
            "/tasks/10": {"data": {"gid": "10", "assignee": {"gid": "7"}}},
            "/tasks/10/stories": {"data": [], "next_page": None},
            "/tasks/10/subtasks": {"data": [], "next_page": None},
        }
    )
    instance = source("asana")
    instance.api.get = asana_api(routes, denied=(denied,))

    tasks = await rows(instance)
    users = await asana_users(instance)
    teams = [t async for t in instance.records(instance.TEAMS_STREAM)]

    assert tasks[0]["_lodge_assignee_email"] == "ada@example.invalid"
    assert set(users) == {"7", "8", "9"}
    assert users["7"]["teams"] == [] and users["7"]["team_gids"] == []
    # Boards come from the project read, which the old login allows.
    assert users["7"]["board_gids"] == ["1"]
    assert teams == []
    warning = {
        "code": "asana_reconnect_for_teams",
        "message": (
            "Reconnect Asana to see teams and team roles. This login was approved "
            "before Lodge asked to read teams."
        ),
    }
    assert instance.sync_warnings == [warning]
    details = instance.finalize_sync(
        session_factory=None, connector=None, processed_document_ids=[]
    )
    assert details["warnings"] == [warning]

    clean = source("asana")
    clean.api.get = asana_api(routes)
    assert (await asana_users(clean))["7"]["team_gids"] == ["50", "51"]
    assert "warnings" not in clean.finalize_sync(
        session_factory=None, connector=None, processed_document_ids=[]
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [404, 500])
async def test_asana_other_team_read_failures_fail_the_sync(status):
    instance = source("asana")
    api = asana_api(asana_org())
    error = ManufacturingApiError(f"API returned HTTP {status}", status=status)

    def get(url):
        if "/team_memberships" in url:
            raise error
        return api(url)

    instance.api.get = Mock(side_effect=get)
    with pytest.raises(ManufacturingApiError) as raised:
        await asana_users(instance)
    assert raised.value is error


@pytest.mark.asyncio
async def test_asana_users_stream_reads_each_workspace_once_with_emails():
    instance = AsanaSource({"access_token": "fixture"}, {"project_ids": ["1", "2"]})
    routes = asana_org()
    routes["/projects/2"] = {
        "data": {"gid": "2", "name": "Ops board", "workspace": {"gid": "900"}, "members": []}
    }
    routes["/workspaces/900/users"] = lambda query: (
        {"data": [{"gid": "8", "name": "B", "email": "b@example.invalid"}], "next_page": None}
        if query.get("offset") == ["next"]
        else {
            "data": [{"gid": "7", "name": "A", "email": "a@example.invalid"}],
            "next_page": {"offset": "next"},
        }
    )
    instance.api.get = asana_api(routes)
    users = [r async for r in instance.records(instance.USERS_STREAM)]
    assert [(u["gid"], u["email"], u["_lodge_workspace_gid"]) for u in users] == [
        ("7", "a@example.invalid", "900"),
        ("8", "b@example.invalid", "900"),
    ]
    urls = [c.args[0] for c in instance.api.get.call_args_list]
    assert sum("/workspaces/900/users" in url for url in urls) == 2
    assert sum(urlsplit(url).path.endswith("/workspaces/900") for url in urls) == 1
    assert instance.keys(instance.USERS_STREAM) == ["gid"]
    assert instance.source_path(instance.USERS_STREAM).endswith("/users")


@pytest.mark.asyncio
async def test_asana_users_arrive_whole_without_pagination_metadata():
    # Asana answers /workspaces/{gid}/users with every user and no next_page.
    instance = source("asana")
    instance.api.get = asana_api(asana_org())
    assert list(await asana_users(instance)) == ["7", "8", "9"]


def test_asana_predicts_tasks_users_and_teams_tables():
    assert AsanaSource.predict_table_names({"project_ids": ["1"]}) == [
        "Asana tasks",
        "Asana users",
        "Asana teams",
    ]


@pytest.mark.asyncio
async def test_asana_users_stream_rejects_a_missing_workspace():
    instance = source("asana")
    instance.api.get = Mock(side_effect=[{"data": {"workspace": None}}])
    with pytest.raises(ManufacturingApiError, match="workspace"):
        [r async for r in instance.records(instance.USERS_STREAM)]


def _expiring_listing(*, refusals: int):
    """Two pages; the token for page two is refused ``refusals`` times first."""
    refused = {"count": 0}

    def listing(query):
        if query.get("offset"):
            if refused["count"] < refusals:
                refused["count"] += 1
                raise ManufacturingApiError("API returned HTTP 400", status=400)
            return {"data": [{"gid": "11"}, {"gid": "12"}], "next_page": None}
        return {"data": [{"gid": "10"}, {"gid": "11"}], "next_page": {"offset": "token"}}

    return listing


@pytest.mark.asyncio
async def test_asana_list_starts_over_when_a_page_token_expires():
    instance = source("asana")
    instance.api.get = asana_api(_board(3, {"/projects/1/tasks": _expiring_listing(refusals=1)}))

    gids = [record["gid"] async for record in instance.records(instance.STREAM_NAME)]

    assert sorted(gids) == ["10", "11", "12"]
    reads = [urlsplit(c.args[0]).path for c in instance.api.get.call_args_list]
    assert reads.count("/api/1.0/tasks/10") == 1


@pytest.mark.asyncio
async def test_asana_list_fails_when_every_fresh_token_is_refused():
    instance = source("asana")
    refusals = instance.PAGE_TOKEN_RESTARTS + 1
    instance.api.get = asana_api(
        _board(3, {"/projects/1/tasks": _expiring_listing(refusals=refusals)})
    )

    with pytest.raises(ManufacturingApiError, match="page token"):
        _ = [record async for record in instance.records(instance.STREAM_NAME)]


@pytest.mark.asyncio
async def test_asana_bad_request_on_the_first_page_is_not_retried():
    instance = source("asana")

    def refused(query):
        raise ManufacturingApiError("API returned HTTP 400", status=400)

    instance.api.get = asana_api({"/projects/1/tasks": refused})

    with pytest.raises(ManufacturingApiError, match="HTTP 400"):
        _ = [record async for record in instance.records(instance.STREAM_NAME)]
    assert len(instance.api.get.call_args_list) == 1
