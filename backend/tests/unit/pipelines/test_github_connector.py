"""Tests for the GitHub connector source."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
import pytest

from backend.core.connectors.sources import github as github_module
from backend.core.connectors.sources.base import SyncMode
from backend.core.connectors.sources.github import (
    GitHubConfigError,
    GitHubRepoIssuesStream,
    GitHubSource,
    _extract_assignees,
    _extract_labels,
    _is_valid_repo_slug,
    _row_from_issue,
)
from backend.core.connectors.sources.registry import SourceRegistry

pytestmark = pytest.mark.unit


def _issue(
    *,
    number: int = 1,
    title: str = "Hello",
    state: str = "open",
    author: str = "user1",
    updated_at: str = "2026-05-19T10:00:00Z",
    created_at: str = "2026-05-19T09:00:00Z",
    closed_at: str | None = None,
    labels: list[str] | None = None,
    assignees: list[str] | None = None,
    is_pr: bool = False,
    merged_at: str | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "number": number,
        "title": title,
        "state": state,
        "user": {"login": author},
        "body": "body text",
        "comments": 3,
        "labels": [{"name": label} for label in (labels or [])],
        "assignees": [{"login": login} for login in (assignees or [])],
        "created_at": created_at,
        "updated_at": updated_at,
        "closed_at": closed_at,
        "html_url": f"https://github.com/owner/repo/issues/{number}",
    }
    if is_pr:
        payload["pull_request"] = {
            "url": f"https://api.github.com/repos/owner/repo/pulls/{number}",
            "merged_at": merged_at,
        }
    return payload


def _config(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {"repos": ["owner/repo"]}
    base.update(overrides)
    return base


def _async_collect(agen) -> list[Any]:
    async def runner() -> list[Any]:
        return [r async for r in agen]

    return asyncio.run(runner())


def _patch_clients(monkeypatch: pytest.MonkeyPatch, handler) -> None:
    transport_sync = httpx.MockTransport(handler)
    transport_async = httpx.MockTransport(handler)
    real_sync = httpx.Client.__init__
    real_async = httpx.AsyncClient.__init__

    def _sync_init(self: httpx.Client, *args: Any, **kwargs: Any) -> None:
        kwargs["transport"] = transport_sync
        real_sync(self, *args, **kwargs)

    def _async_init(self: httpx.AsyncClient, *args: Any, **kwargs: Any) -> None:
        kwargs["transport"] = transport_async
        real_async(self, *args, **kwargs)

    monkeypatch.setattr(httpx.Client, "__init__", _sync_init)
    monkeypatch.setattr(httpx.AsyncClient, "__init__", _async_init)


# -----------------------------------------------------------------------------
# Registry + spec
# -----------------------------------------------------------------------------


def test_github_is_registered() -> None:
    assert SourceRegistry.get("github") is GitHubSource


def test_spec_requires_repos_and_token() -> None:
    spec = GitHubSource.spec()
    assert spec.connector_type == "github"
    assert spec.config_schema["required"] == ["repos"]
    assert spec.credentials_schema["required"] == ["personal_access_token"]


def test_spec_marks_token_as_secret() -> None:
    schema = GitHubSource.spec().credentials_schema["properties"]["personal_access_token"]
    assert schema.get("x-lodge-secret") is True
    assert schema.get("format") == "password"


def test_preview_output_kinds_is_tables() -> None:
    assert GitHubSource.preview_output_kinds({}) == ("tables",)


# -----------------------------------------------------------------------------
# Repo-slug validation
# -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "slug",
    [
        "facebook/react",
        "rust-lang/rust",
        "torvalds/linux",
        "a/b",
        "user.name/repo.name",
    ],
)
def test_valid_repo_slug_accepted(slug: str) -> None:
    assert _is_valid_repo_slug(slug) is True


@pytest.mark.parametrize(
    "slug",
    [
        "",
        "noslash",
        "too/many/slashes",
        "/leading-slash",
        "trailing/",
        "-bad/owner",
        "ok/with spaces",
    ],
)
def test_invalid_repo_slug_rejected(slug: str) -> None:
    assert _is_valid_repo_slug(slug) is False


def test_rejects_too_many_repos() -> None:
    with pytest.raises(GitHubConfigError, match="max"):
        GitHubSource(
            credentials={"personal_access_token": "t"},
            config={"repos": [f"owner/repo{i}" for i in range(25)]},
        )


# -----------------------------------------------------------------------------
# Config validation
# -----------------------------------------------------------------------------


def test_rejects_missing_token() -> None:
    with pytest.raises(GitHubConfigError, match="personal_access_token"):
        GitHubSource(credentials={}, config=_config())


def test_rejects_blank_token() -> None:
    with pytest.raises(GitHubConfigError, match="personal_access_token"):
        GitHubSource(credentials={"personal_access_token": "   "}, config=_config())


@pytest.mark.parametrize("bad", [None, [], "facebook/react", [42]])
def test_rejects_malformed_repos(bad: Any) -> None:
    with pytest.raises(GitHubConfigError):
        GitHubSource(
            credentials={"personal_access_token": "t"},
            config={"repos": bad},
        )


def test_rejects_invalid_repo_format() -> None:
    with pytest.raises(GitHubConfigError, match="not a valid"):
        GitHubSource(
            credentials={"personal_access_token": "t"},
            config={"repos": ["noslash"]},
        )


@pytest.mark.parametrize("bad", [0, 10_001, True, "100"])
def test_rejects_out_of_range_max_issues(bad: Any) -> None:
    with pytest.raises(GitHubConfigError, match="max_issues_per_repo_per_sync"):
        GitHubSource(
            credentials={"personal_access_token": "t"},
            config=_config(max_issues_per_repo_per_sync=bad),
        )


def test_repr_does_not_leak_token() -> None:
    source = GitHubSource(
        credentials={"personal_access_token": "ghp_SECRETSHOULDNOTRENDER"},
        config=_config(),
    )
    assert "ghp_SECRETSHOULDNOTRENDER" not in repr(source)


# -----------------------------------------------------------------------------
# Helpers
# -----------------------------------------------------------------------------


def test_extract_labels_joins_names() -> None:
    labels = [{"name": "bug"}, {"name": "p1"}, {"name": ""}]
    assert _extract_labels(labels) == "bug, p1"


def test_extract_labels_returns_none_for_empty() -> None:
    assert _extract_labels([]) is None
    assert _extract_labels(None) is None


def test_extract_assignees_joins_logins() -> None:
    assignees = [{"login": "alice"}, {"login": "bob"}]
    assert _extract_assignees(assignees) == "alice, bob"


def test_row_from_issue_populates_columns() -> None:
    row = _row_from_issue(
        repo="owner/repo",
        issue=_issue(number=42, title="Bug", labels=["p1", "bug"], assignees=["alice"]),
        synced_at="2026-05-19T12:00:00+00:00",
    )
    assert row is not None
    assert row["repo"] == "owner/repo"
    assert row["number"] == 42
    assert row["title"] == "Bug"
    assert row["state"] == "open"
    assert row["author"] == "user1"
    assert row["labels"] == "p1, bug"
    assert row["assignees"] == "alice"
    assert row["is_pull_request"] is False
    assert row["merged_at"] is None
    assert row["synced_at"] == "2026-05-19T12:00:00+00:00"


def test_row_from_issue_marks_pull_requests() -> None:
    row = _row_from_issue(
        repo="owner/repo",
        issue=_issue(number=99, is_pr=True, merged_at="2026-05-19T11:00:00Z"),
        synced_at="2026-05-19T12:00:00+00:00",
    )
    assert row is not None
    assert row["is_pull_request"] is True
    assert row["merged_at"] == "2026-05-19T11:00:00Z"


# -----------------------------------------------------------------------------
# check_connection
# -----------------------------------------------------------------------------


def test_check_connection_succeeds_for_valid_token(monkeypatch: pytest.MonkeyPatch) -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=json.dumps({"login": "tester"}).encode())

    _patch_clients(monkeypatch, handler)
    source = GitHubSource(credentials={"personal_access_token": "t"}, config=_config())
    ok, reason = source.check_connection()
    assert ok is True


def test_check_connection_reports_401_for_bad_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(401, content=b'{"message":"Bad credentials"}')

    _patch_clients(monkeypatch, handler)
    source = GitHubSource(credentials={"personal_access_token": "wrong"}, config=_config())
    ok, reason = source.check_connection()
    assert ok is False
    assert reason is not None and "personal access token" in reason


def test_check_connection_handles_network_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("dns")

    _patch_clients(monkeypatch, handler)
    source = GitHubSource(credentials={"personal_access_token": "t"}, config=_config())
    ok, reason = source.check_connection()
    assert ok is False


# -----------------------------------------------------------------------------
# Stream iteration
# -----------------------------------------------------------------------------


def test_stream_yields_one_record_per_issue(monkeypatch: pytest.MonkeyPatch) -> None:
    issues = [_issue(number=1), _issue(number=2, is_pr=True)]

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=json.dumps(issues).encode())

    _patch_clients(monkeypatch, handler)
    source = GitHubSource(credentials={"personal_access_token": "t"}, config=_config())
    stream = source.streams()[0]
    records = _async_collect(stream.read_records(SyncMode.INCREMENTAL, stream_state=None))
    assert [r.data["number"] for r in records] == [1, 2]
    assert records[1].data["is_pull_request"] is True


def test_stream_paginates_until_short_page(monkeypatch: pytest.MonkeyPatch) -> None:
    pages = {
        "1": [_issue(number=i, updated_at=f"2026-05-{i:02d}T10:00:00Z") for i in range(1, 4)],
        "2": [_issue(number=i, updated_at=f"2026-05-{i:02d}T10:00:00Z") for i in range(4, 7)],
        "3": [],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        page = request.url.params.get("page", "1")
        return httpx.Response(200, content=json.dumps(pages.get(page, [])).encode())

    _patch_clients(monkeypatch, handler)
    # Force per_page boundary by maxing the cap above the dataset size
    source = GitHubSource(
        credentials={"personal_access_token": "t"},
        config=_config(max_issues_per_repo_per_sync=100),
    )
    stream = source.streams()[0]
    records = _async_collect(stream.read_records(SyncMode.INCREMENTAL, stream_state=None))
    # Page 1 has 3 items (< per_page=100) -> loop breaks immediately after
    assert len(records) == 3


def test_stream_forwards_since_cursor_to_api(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, str | None] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["since"] = request.url.params.get("since")
        return httpx.Response(200, content=json.dumps([]).encode())

    _patch_clients(monkeypatch, handler)
    source = GitHubSource(credentials={"personal_access_token": "t"}, config=_config())
    stream = source.streams()[0]
    _async_collect(
        stream.read_records(SyncMode.INCREMENTAL, stream_state={"since": "2026-05-19T00:00:00Z"})
    )
    assert captured["since"] == "2026-05-19T00:00:00Z"


def test_stream_fails_when_the_only_repo_is_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(404, content=b"")

    _patch_clients(monkeypatch, handler)
    source = GitHubSource(
        credentials={"personal_access_token": "t"},
        config={"repos": ["owner/nonexistent"]},
    )
    stream = source.streams()[0]
    with pytest.raises(GitHubConfigError, match="owner/nonexistent"):
        _async_collect(stream.read_records(SyncMode.INCREMENTAL, stream_state=None))


def test_stream_respects_max_issues_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    issues = [
        _issue(number=i, updated_at=f"2026-05-{(i % 28) + 1:02d}T10:00:00Z") for i in range(1, 11)
    ]

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=json.dumps(issues).encode())

    _patch_clients(monkeypatch, handler)
    source = GitHubSource(
        credentials={"personal_access_token": "t"},
        config=_config(max_issues_per_repo_per_sync=3),
    )
    stream = source.streams()[0]
    records = _async_collect(stream.read_records(SyncMode.INCREMENTAL, stream_state=None))
    assert len(records) == 3


def test_get_updated_state_advances_per_repo_cursor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    issues = [_issue(number=1, updated_at="2026-05-19T10:00:00Z")]

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=json.dumps(issues).encode())

    _patch_clients(monkeypatch, handler)
    source = GitHubSource(credentials={"personal_access_token": "t"}, config=_config())
    stream = source.streams()[0]
    records = _async_collect(stream.read_records(SyncMode.INCREMENTAL, stream_state=None))
    new_state = stream.get_updated_state(None, records[-1].data)
    assert new_state == {"since": "2026-05-19T10:00:00Z"}


def test_include_closed_false_sends_state_open(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, str | None] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["state"] = request.url.params.get("state")
        return httpx.Response(200, content=json.dumps([]).encode())

    _patch_clients(monkeypatch, handler)
    source = GitHubSource(
        credentials={"personal_access_token": "t"},
        config=_config(include_closed=False),
    )
    stream = source.streams()[0]
    _async_collect(stream.read_records(SyncMode.INCREMENTAL, stream_state=None))
    assert captured["state"] == "open"


# -----------------------------------------------------------------------------
# Error classification
# -----------------------------------------------------------------------------


def _http_status_error(status: int, body: str = "") -> httpx.HTTPStatusError:
    request = httpx.Request("GET", f"{github_module._GITHUB_BASE}/user")
    response = httpx.Response(status, request=request, text=body)
    return httpx.HTTPStatusError("boom", request=request, response=response)


def test_categorize_error_maps_401_to_auth_revoked() -> None:
    error = GitHubSource.categorize_error(_http_status_error(401))
    assert error.kind == "auth_revoked"


def test_categorize_error_distinguishes_403_rate_limit_from_permission() -> None:
    rate = GitHubSource.categorize_error(_http_status_error(403, body="API rate limit exceeded"))
    perm = GitHubSource.categorize_error(_http_status_error(403, body="must have admin"))
    assert rate.kind == "rate_limited"
    assert perm.kind == "permission_drift"


def test_categorize_error_maps_404_to_config_invalid() -> None:
    assert GitHubSource.categorize_error(_http_status_error(404)).kind == "config_invalid"


def test_categorize_error_maps_5xx_to_upstream_5xx() -> None:
    assert GitHubSource.categorize_error(_http_status_error(503)).kind == "upstream_5xx"


def test_categorize_error_maps_429_with_retry_after() -> None:
    request = httpx.Request("GET", f"{github_module._GITHUB_BASE}/user")
    response = httpx.Response(429, headers={"Retry-After": "60"}, request=request)
    exc = httpx.HTTPStatusError("too many", request=request, response=response)
    error = GitHubSource.categorize_error(exc)
    assert error.kind == "rate_limited"
    assert error.retry_after == 60


def test_categorize_error_maps_network() -> None:
    assert GitHubSource.categorize_error(httpx.ConnectError("dns")).kind == "network"


def test_stream_class_metadata() -> None:
    assert GitHubRepoIssuesStream.state_mode == "internal"
    assert GitHubRepoIssuesStream.emit_documents is False
    assert GitHubRepoIssuesStream.cursor_field == "updated_at"
