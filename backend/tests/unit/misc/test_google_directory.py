"""Directory pagination, read-only grants, cancellation and safe failure."""

import json
import uuid
from types import SimpleNamespace

import httpx
import pytest

from backend.core.connectors.oauth.providers import GOOGLE_DIRECTORY_OAUTH, get_provider
from backend.core.connectors.providers.connection_access import ConnectionUnavailable
from backend.core.connectors.sources import google_directory as module
from backend.core.connectors.sources.base import SyncMode
from backend.core.connectors.sources.google_directory import (
    GoogleDirectoryError,
    GoogleDirectorySource,
)

pytestmark = pytest.mark.unit


def source(monkeypatch, responses, config=None):
    instance = GoogleDirectorySource({"__lodge_actor_id": "actor"}, config or {})
    connector = SimpleNamespace(id=uuid.uuid4(), project_id=uuid.uuid4(), tenant_id=uuid.uuid4())
    instance.bind_runtime(session_factory=object(), connector=connector)
    grants = []
    calls = []

    def grant(factory, **kwargs):
        grants.append(kwargs)
        return SimpleNamespace(credentials={"access_token": "fixture-token"})

    def send(method, url, **kwargs):
        calls.append((method, url, dict(kwargs["params"])))
        assert kwargs["headers"] == {"Authorization": "Bearer fixture-token"}
        result = responses.pop(0)
        if isinstance(result, Exception):
            raise result
        return httpx.Response(200, json=result)

    monkeypatch.setattr(module, "open_connection", grant)
    monkeypatch.setattr(module, "send", send)
    return instance, calls, grants


async def read(instance):
    return [row async for row in instance.streams()[0].read_records(SyncMode.FULL_REFRESH)]


@pytest.mark.asyncio
async def test_all_pages_and_complete_source_records(monkeypatch):
    user = {
        "id": "u1",
        "primaryEmail": "a@example.invalid",
        "name": {"fullName": "Staff"},
        "relations": [{"type": "manager", "value": "manager@example.invalid"}],
    }
    instance, calls, grants = source(
        monkeypatch,
        [
            {"users": [user], "nextPageToken": "users2"},
            {"users": [{"id": "u2", "suspended": True}]},
        ],
    )
    progress = []
    instance.set_progress_reporter(progress.append)
    records = await read(instance)
    assert instance.complete
    assert len(records) == 2
    assert json.loads(instance.rows[0]["source_json"]) == user
    assert instance.rows[1]["suspended"] is True
    assert calls[1][2]["pageToken"] == "users2"
    assert all(call[0] == "GET" for call in calls)
    assert len(grants) == len(calls)
    assert all(
        g["action"] == "read"
        and g["project_id"] == instance.connector.project_id
        and g["tenant_id"] == instance.connector.tenant_id
        for g in grants
    )
    assert progress


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "payload",
    [{"users": None}, {"users": [{"id": 42}]}, {"users": [{"id": ""}]}, {"nextPageToken": ""}],
)
async def test_invalid_page_never_publishes_a_snapshot(monkeypatch, payload):
    instance, _, _ = source(monkeypatch, [payload])
    with pytest.raises(GoogleDirectoryError):
        await read(instance)
    assert not instance.complete
    with pytest.raises(GoogleDirectoryError, match="incomplete"):
        instance.finalize_sync(session_factory=None, connector=None, processed_document_ids=[])


@pytest.mark.asyncio
async def test_repeated_page_token_fails_instead_of_looping(monkeypatch):
    instance, calls, _ = source(monkeypatch, [{"nextPageToken": "same"}, {"nextPageToken": "same"}])
    with pytest.raises(GoogleDirectoryError, match="pagination"):
        await read(instance)
    assert len(calls) == 2


@pytest.mark.asyncio
async def test_revoked_grant_between_pages_stops_before_using_token(monkeypatch):
    instance, calls, _ = source(monkeypatch, [{"users": [{"id": "u1"}], "nextPageToken": "next"}])
    iterator = instance.streams()[0].read_records(SyncMode.FULL_REFRESH)
    await anext(iterator)

    def denied(*args, **kwargs):
        raise ConnectionUnavailable("The connection is unavailable in this project.")

    monkeypatch.setattr(module, "open_connection", denied)
    with pytest.raises(GoogleDirectoryError, match="unavailable"):
        await anext(iterator)
    assert len(calls) == 1
    assert not instance.complete


@pytest.mark.asyncio
async def test_cancellation_prevents_next_request_and_publication(monkeypatch):
    instance, calls, _ = source(monkeypatch, [{"users": [{"id": "u1"}], "nextPageToken": "next"}])
    iterator = instance.streams()[0].read_records(SyncMode.FULL_REFRESH)
    await anext(iterator)
    instance.set_cancel_checker(lambda: True)
    with pytest.raises(GoogleDirectoryError, match="cancelled"):
        await anext(iterator)
    assert len(calls) == 1


def test_failed_admin_permission_explains_what_to_fix(monkeypatch):
    instance, _, _ = source(monkeypatch, [GoogleDirectoryError("Forbidden", status_code=403)])
    ok, message = instance.check_connection()
    assert not ok
    assert "Workspace administrator" in message
    assert "Admin SDK API" in message


def test_shared_google_registration_is_read_only_and_separate_from_mail():
    assert get_provider("google_directory") is GOOGLE_DIRECTORY_OAUTH
    assert GOOGLE_DIRECTORY_OAUTH.required_apis == ("Admin SDK API",)
    from backend.api.connectors.oauth_access import provider_for_access

    assert [
        s.split("/")[-1] for s in provider_for_access(GOOGLE_DIRECTORY_OAUTH, ["read"]).scopes
    ] == ["admin.directory.user.readonly", "openid", "email"]
    assert any(
        scope.endswith(".user.alias")
        for scope in provider_for_access(
            GOOGLE_DIRECTORY_OAUTH, ["google_directory.Alias.create"]
        ).scopes
    )
    assert GOOGLE_DIRECTORY_OAUTH.tenant_secret_namespace == "oauth.google"


@pytest.mark.asyncio
async def test_preview_keeps_the_complete_sample_and_never_publishes(monkeypatch):
    user = {
        "id": "u",
        "primaryEmail": "staff@example.invalid",
        "name": {"fullName": "Staff"},
        "relations": [{"type": "manager", "value": "m" * 2000}],
    }
    instance, calls, _ = source(monkeypatch, [{"users": [user]}])
    result = await instance.preview_sync(session_factory=None, connector=None, streams=[])
    assert result["records"][0]["data"] == user
    assert calls[0][2]["maxResults"] == 5
    assert not instance.complete
    assert "five complete" in result["warnings"][0]


@pytest.mark.parametrize("errors", [None, {}, [{"reason": "userRateLimitExceeded"}]])
def test_google_quota_errors_are_classified_without_crashing(errors):
    from backend.core.connectors.sources.errors import ConnectorErrorKind

    result = GoogleDirectoryError(
        "Google refused", status_code=403, response={"error": {"errors": errors}}
    ).connector_error()
    expected = (
        ConnectorErrorKind.RATE_LIMITED
        if isinstance(errors, list)
        else ConnectorErrorKind.PERMISSION_DRIFT
    )
    assert result.kind == expected


def test_finalization_refuses_a_different_project(monkeypatch):
    instance, _, _ = source(monkeypatch, [])
    instance.complete = True
    other = SimpleNamespace(
        id=instance.connector.id, project_id=uuid.uuid4(), tenant_id=instance.connector.tenant_id
    )
    with pytest.raises(GoogleDirectoryError, match="does not match"):
        instance.finalize_sync(session_factory=None, connector=other, processed_document_ids=[])
