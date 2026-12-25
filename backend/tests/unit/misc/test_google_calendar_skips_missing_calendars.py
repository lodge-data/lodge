"""A deleted or unshared calendar is skipped; the other calendars still sync."""

import uuid
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest
import respx

from backend.core.connectors.providers.connection_access import ConnectionGrant
from backend.core.connectors.providers.google_calendar.client import GoogleCalendarError
from backend.core.connectors.sources.base import SyncMode
from backend.core.connectors.sources.google_calendar import GoogleCalendarSource

pytestmark = pytest.mark.unit

CAL_API = "https://www.googleapis.com/calendar/v3"
FORBIDDEN = {"error": {"errors": [{"reason": "forbidden"}]}}
NOT_FOUND = {"error": {"errors": [{"reason": "notFound"}]}}


def make_source(monkeypatch, calendar_ids):
    monkeypatch.setattr(
        "backend.core.connectors.providers.google_calendar.client.open_connection",
        lambda *_a, **_k: ConnectionGrant(credentials={"access_token": "g"}, config={}),
    )
    source = GoogleCalendarSource({}, {"calendar_ids": calendar_ids})
    connector = SimpleNamespace(id=uuid.uuid4(), project_id=uuid.uuid4(), tenant_id=uuid.uuid4())
    source.bind_runtime(session_factory=Mock(), connector=connector)
    return source


def list_calendars(*ids):
    respx.get(f"{CAL_API}/users/me/calendarList").mock(
        return_value=httpx.Response(
            200, json={"items": [{"id": value, "summary": value} for value in ids]}
        )
    )


def events(calendar_id, *event_ids, status=200, body=None):
    payload = body or {
        "items": [{"id": value, "summary": value} for value in event_ids],
        "nextSyncToken": f"token-{calendar_id}",
    }
    return respx.get(f"{CAL_API}/calendars/{calendar_id}/events").mock(
        return_value=httpx.Response(status, json=payload)
    )


async def drain(source):
    stream = source.streams()[0]
    rows = [r.data async for r in stream.read_records(SyncMode.INCREMENTAL, None)]
    return stream, rows


@pytest.mark.asyncio
@respx.mock
async def test_calendar_missing_from_list_is_skipped_and_named(monkeypatch):
    source = make_source(monkeypatch, ["games", "removed"])
    list_calendars("games")
    events("games", "e1")
    stream, rows = await drain(source)
    assert [row["id"] for row in rows] == ["e1"]
    assert stream.tokens == {"games": "token-games"}
    skipped = list(source.skipped_items)
    assert [(s.kind, s.item) for s in skipped] == [("Google calendar", "removed")]
    assert "Share it again" in skipped[0].reason


@pytest.mark.asyncio
@respx.mock
@pytest.mark.parametrize(("status", "body"), [(404, NOT_FOUND), (403, FORBIDDEN)])
async def test_calendar_refused_on_event_read_is_skipped(monkeypatch, status, body):
    source = make_source(monkeypatch, ["games", "gone"])
    list_calendars("games", "gone")
    events("games", "e1")
    events("gone", status=status, body=body)
    stream, rows = await drain(source)
    assert [row["id"] for row in rows] == ["e1"]
    assert [s.item for s in source.skipped_items] == ["gone"]
    assert "gone" not in stream.tokens


@pytest.mark.asyncio
@respx.mock
async def test_skipped_calendar_keeps_its_stored_sync_token(monkeypatch):
    source = make_source(monkeypatch, ["games", "gone"])
    list_calendars("games", "gone")
    events("games", "e1")
    events("gone", status=404, body=NOT_FOUND)
    stream = source.streams()[0]
    state = {"sync_tokens": {"gone": "old-token"}}
    [r async for r in stream.read_records(SyncMode.INCREMENTAL, state)]
    assert stream.get_updated_state(state, {})["sync_tokens"]["gone"] == "old-token"


@pytest.mark.asyncio
@respx.mock
async def test_every_calendar_missing_from_list_still_fails(monkeypatch):
    source = make_source(monkeypatch, ["a", "b"])
    list_calendars("games")
    with pytest.raises(GoogleCalendarError, match="a, b") as raised:
        await drain(source)
    assert raised.value.status_code == 404


@pytest.mark.asyncio
@respx.mock
async def test_every_calendar_refused_on_event_read_still_fails(monkeypatch):
    source = make_source(monkeypatch, ["a", "b"])
    list_calendars("a", "b")
    events("a", status=404, body=NOT_FOUND)
    events("b", status=403, body=FORBIDDEN)
    with pytest.raises(GoogleCalendarError, match="a, b") as raised:
        await drain(source)
    assert raised.value.status_code == 403


@pytest.mark.asyncio
@respx.mock
async def test_all_calendars_mode_fails_when_none_readable(monkeypatch):
    source = make_source(monkeypatch, [])
    list_calendars("a")
    events("a", status=404, body=NOT_FOUND)
    with pytest.raises(GoogleCalendarError, match="a"):
        await drain(source)


@pytest.mark.asyncio
@respx.mock
@pytest.mark.parametrize(
    ("status", "body"),
    [
        (401, {"error": {"message": "Invalid Credentials"}}),
        (429, {"error": {"errors": [{"reason": "rateLimitExceeded"}]}}),
        (403, {"error": {"errors": [{"reason": "userRateLimitExceeded"}]}}),
        (403, {"error": {"details": [{"reason": "RATE_LIMIT_EXCEEDED"}]}}),
        (403, {"error": {"message": "Quota exceeded for quota metric 'Queries'"}}),
        (403, {"error": {"errors": [{"reason": "accessNotConfigured"}]}}),
        (403, {"error": {"errors": [{"reason": "insufficientPermissions"}]}}),
        (500, {"error": {"message": "Backend Error"}}),
        (503, {"error": {"message": "Backend Error"}}),
    ],
)
async def test_other_refusals_on_one_calendar_still_raise(monkeypatch, status, body):
    source = make_source(monkeypatch, ["games", "other"])
    list_calendars("games", "other")
    events("games", status=status, body=body)
    events("other", "e1")
    with pytest.raises(GoogleCalendarError) as raised:
        await drain(source)
    assert raised.value.status_code == status
    assert len(source.skipped_items) == 0
