"""Salesloft reads and writes against recorded-shape API responses."""

import asyncio
import json
import uuid
from unittest.mock import Mock

import pytest

from backend.core.connectors.providers.rest_api import ProviderApiError
from backend.core.connectors.providers.salesloft.writeback import SalesloftWriter
from backend.core.connectors.runtime import SyncCancelledError
from backend.core.connectors.sources.base import SyncMode
from backend.core.connectors.sources.errors import ConnectorErrorKind
from backend.core.connectors.sources.salesloft import SalesloftSource
from backend.core.connectors.writers import ConnectorWriteError, WriteContext, get_writer
from backend.tests.unit.misc._http_json_test_helpers import drain_stream
from backend.tests.unit.misc.rest_provider_fakes import (
    ProviderRouter,
    Route,
    body,
    fixture,
    no_param,
)

PEOPLE = "/v2/people"
T1, T2, T3 = (
    "2026-10-01T09:00:00.000000-04:00",
    "2026-10-02T09:00:00.000000-04:00",
    "2026-10-03T09:00:00.000000-04:00",
)


def sl(name):
    return fixture("salesloft", name)


def person(person_id, updated_at):
    return {
        "id": person_id,
        "updated_at": updated_at,
        "email_address": f"p{person_id}@example.com",
        "owner": {"_href": "https://api.salesloft.com/v2/users/9", "id": 9},
    }


def page(*records):
    return {
        "metadata": {"filtering": {}, "paging": {"per_page": 2}, "sorting": {}},
        "data": list(records),
    }


def cursor(updated_at, page_number):
    def matches(request):
        params = request.url.params
        return params.get("updated_at[gte]") == updated_at and params.get("page") == str(
            page_number
        )

    return matches


def source(monkeypatch, objects=("people",)):
    monkeypatch.setattr("backend.core.connectors.providers.salesloft.client.PAGE_SIZE", 2)
    source = SalesloftSource({"access_token": "token-1"}, {"objects": list(objects)})
    committed: list[tuple[str, list[dict]]] = []
    source.sync.commit = lambda stream, label, rows: committed.append((stream, list(rows)))
    return source, committed


def people_routes():
    # Page one advances the cursor to T2; the next page shares T2 entirely, so
    # paging continues within that timestamp before the final short page.
    return [
        Route(
            "GET", PEOPLE, body=page(person(1, T1), person(2, T2)), when=no_param("updated_at[gte]")
        ),
        Route("GET", PEOPLE, body=page(person(2, T2), person(3, T2)), when=cursor(T2, 1)),
        Route("GET", PEOPLE, body=page(person(4, T3)), when=cursor(T2, 2)),
    ]


def test_people_walk_the_updated_at_cursor_without_duplicates_or_deep_pages(monkeypatch):
    router = ProviderRouter(people_routes())
    router.install(monkeypatch)
    salesloft, committed = source(monkeypatch)

    asyncio.run(drain_stream(salesloft.streams()[0], SyncMode.FULL_REFRESH))

    assert router.routes == []
    rows = committed[0][1]
    assert [row["id"] for row in rows] == [1, 2, 3, 4]
    assert json.loads(rows[0]["owner"]) == {
        "_href": "https://api.salesloft.com/v2/users/9",
        "id": 9,
    }
    first = router.requests[0].url.params
    assert (first["sort_by"], first["sort_direction"], first["per_page"]) == (
        "updated_at",
        "ASC",
        "2",
    )
    assert max(int(r.url.params["page"]) for r in router.requests) == 2


def test_rate_limit_waits_then_resumes(monkeypatch):
    limited = Route(
        "GET", PEOPLE, status=429, body=sl("error_rate_limit"), headers={"Retry-After": "0"}
    )
    router = ProviderRouter([limited, *people_routes()])
    router.install(monkeypatch)
    salesloft, committed = source(monkeypatch)

    asyncio.run(drain_stream(salesloft.streams()[0], SyncMode.FULL_REFRESH))

    assert [row["id"] for row in committed[0][1]] == [1, 2, 3, 4]


def test_persistent_rate_limit_is_classified(monkeypatch):
    limited = [
        Route(
            "GET",
            PEOPLE,
            status=429,
            body=sl("error_rate_limit"),
            headers={"Retry-After": "7", "x-request-id": "req-1"},
        )
        for _ in range(5)
    ]
    monkeypatch.setattr("backend.core.connectors.providers.rest_api.READ_ATTEMPTS", 1)
    ProviderRouter(limited).install(monkeypatch)
    salesloft, _ = source(monkeypatch)

    with pytest.raises(ProviderApiError) as caught:
        asyncio.run(drain_stream(salesloft.streams()[0], SyncMode.FULL_REFRESH))

    error = SalesloftSource.categorize_error(caught.value)
    assert error.kind == ConnectorErrorKind.RATE_LIMITED
    assert error.retry_after == 7
    assert caught.value.request_id == "req-1"


def test_cancellation_stops_before_the_next_page(monkeypatch):
    router = ProviderRouter(people_routes())
    router.install(monkeypatch)
    salesloft, committed = source(monkeypatch)
    seen: list[int] = []
    salesloft.set_cancel_checker(lambda: bool(seen))

    async def read():
        async for _record in salesloft.streams()[0].read_records(SyncMode.FULL_REFRESH):
            seen.append(1)

    with pytest.raises(SyncCancelledError):
        asyncio.run(read())
    assert len(router.requests) == 1
    assert committed == []


def test_record_without_updated_at_cannot_be_paged_safely(monkeypatch):
    ProviderRouter([Route("GET", PEOPLE, body=page({"id": 1}, {"id": 2}))]).install(monkeypatch)
    salesloft, _ = source(monkeypatch)
    with pytest.raises(ProviderApiError, match="without updated_at"):
        asyncio.run(drain_stream(salesloft.streams()[0], SyncMode.FULL_REFRESH))


def test_every_selected_object_reads_from_its_own_endpoint(monkeypatch):
    salesloft, _ = source(
        monkeypatch,
        ("accounts", "cadences", "cadence_memberships", "email_activities", "call_activities"),
    )
    paths = [
        "/v2/accounts",
        "/v2/cadences",
        "/v2/cadence_memberships",
        "/v2/activities/emails",
        "/v2/activities/calls",
    ]
    router = ProviderRouter(
        [Route("GET", path, body=page({"id": 1, "updated_at": T1})) for path in paths]
    )
    router.install(monkeypatch)

    for stream in salesloft.streams():
        asyncio.run(drain_stream(stream, SyncMode.FULL_REFRESH))

    assert [r.url.path for r in router.requests] == paths


def test_check_connection_identifies_the_team(monkeypatch):
    ProviderRouter([Route("GET", "/v2/me", body=sl("me"))]).install(monkeypatch)
    assert SalesloftSource({"access_token": "token-1"}, {}).check_connection() == (True, None)


def test_check_connection_reports_the_provider_refusal(monkeypatch):
    ProviderRouter([Route("GET", "/v2/me", status=401, body={"error": "Unauthorized"})]).install(
        monkeypatch
    )
    ok, reason = SalesloftSource({"access_token": "expired"}, {}).check_connection()
    assert not ok and "HTTP 401" in reason and "Unauthorized" in reason


# Writer


def context(before_write=None):
    return WriteContext(
        session_factory=Mock(),
        connector_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        actor_id=uuid.uuid4(),
        background=False,
        before_write=before_write,
    )


@pytest.fixture
def actions(monkeypatch):
    seen: list[str] = []
    monkeypatch.setattr(
        "backend.core.connectors.providers.rest_api.writer_token_reader",
        lambda _api, _context: lambda action: seen.append(action) or "write-token",
    )
    return seen


def test_writer_contract_exposes_record_types():
    writer = get_writer("salesloft")
    assert isinstance(writer, SalesloftWriter)
    kinds = {kind.name: kind for kind in writer.record_types}
    assert kinds["Person"].operations == ("create", "update")
    assert kinds["CadenceMembership"].operations == ("create", "remove")
    assert kinds["Person"].output_fields == ("id", "updated_at")


@pytest.mark.parametrize(
    ("record_type", "operation", "record", "message"),
    [
        ("Person", "create", {"first_name": "A"}, "email_address, or phone and last_name"),
        ("Person", "create", {"id": 1, "email_address": "a@b.c"}, "must not include"),
        ("Person", "update", {"id": 1, "do_not_contact": True}, "updated_at"),
        ("Person", "update", {"id": 0, "updated_at": "t", "title": "x"}, "positive whole number"),
        ("CadenceMembership", "create", {"person_id": 1}, "cadence_id"),
        (
            "CadenceMembership",
            "create",
            {"person_id": 1, "cadence_id": 2, "step": 3},
            "remove step",
        ),
        ("CadenceMembership", "remove", {"id": 88}, "added_at"),
        ("CadenceMembership", "remove", {"id": True, "added_at": "t"}, "positive whole number"),
    ],
)
def test_writer_rejects_records_salesloft_would_refuse(record_type, operation, record, message):
    with pytest.raises(ConnectorWriteError, match=message):
        SalesloftWriter().validate(record_type, operation, record)


def test_receipt_keys_carry_the_reviewed_version():
    writer = SalesloftWriter()
    assert (
        writer.receipt_key(
            record_type="Person", operation="update", record={"updated_at": "u"}, target_key="t"
        )
        == "t:u"
    )
    assert (
        writer.receipt_key(
            record_type="CadenceMembership",
            operation="remove",
            record={"added_at": "a"},
            target_key="t",
        )
        == "t:a"
    )
    assert (
        writer.receipt_key(record_type="Person", operation="create", record={}, target_key="t")
        == "t"
    )


def test_cadence_adds_are_keyed_per_run():
    writer = SalesloftWriter()
    add = {"person_id": 1, "cadence_id": 2}
    key = writer.receipt_key(
        record_type="CadenceMembership",
        operation="create",
        record=add,
        target_key="t",
        request_key="r",
    )
    assert key == "t:r"
    person = writer.receipt_key(
        record_type="Person", operation="create", record={}, target_key="t", request_key="r"
    )
    assert person == "t"


def test_account_identity_is_the_team(monkeypatch, actions):
    ProviderRouter([Route("GET", "/v2/me", body=sl("me"))]).install(monkeypatch)
    assert SalesloftWriter().account_identity(context()) == "salesloft:team:4242"


def test_add_to_cadence_sends_ids_as_query_parameters(monkeypatch, actions):
    router = ProviderRouter(
        [Route("POST", "/v2/cadence_memberships", body=sl("membership_created"))]
    )
    router.install(monkeypatch)
    before_write = Mock()

    result = SalesloftWriter().write(
        context(before_write),
        record_type="CadenceMembership",
        operation="create",
        record={"person_id": "18", "cadence_id": 5},
        request_id="r",
    )

    assert result["id"] == "89" and result["current_state"] == "staged"
    assert dict(router.requests[0].url.params) == {"person_id": "18", "cadence_id": "5"}
    before_write.assert_called_once()
    assert actions == ["salesloft.CadenceMembership.create"]


def test_remove_from_cadence_checks_added_at_then_deletes(monkeypatch, actions):
    router = ProviderRouter(
        [
            Route("GET", "/v2/cadence_memberships/88", body=sl("membership_88")),
            Route("DELETE", "/v2/cadence_memberships/88", status=204),
        ]
    )
    router.install(monkeypatch)
    calls: list[int] = []
    before_write = Mock(side_effect=lambda: calls.append(len(router.requests)))

    result = SalesloftWriter().write(
        context(before_write),
        record_type="CadenceMembership",
        operation="remove",
        record={"id": 88, "added_at": "2026-10-01T13:00:00Z"},
        request_id="r",
    )

    assert result == {"id": "88", "removed": True}
    assert calls == [1]
    assert actions[-1] == "salesloft.CadenceMembership.remove"


def test_remove_after_a_re_add_is_refused_as_stale(monkeypatch, actions):
    router = ProviderRouter([Route("GET", "/v2/cadence_memberships/88", body=sl("membership_88"))])
    router.install(monkeypatch)

    with pytest.raises(ConnectorWriteError, match="changed after it was reviewed") as caught:
        SalesloftWriter().write(
            context(),
            record_type="CadenceMembership",
            operation="remove",
            record={"id": 88, "added_at": "2026-09-01T09:00:00-04:00"},
            request_id="r",
        )
    assert caught.value.status_code == 409
    assert [r.method for r in router.requests] == ["GET"]


def test_remove_when_already_off_cadence_sends_nothing(monkeypatch, actions):
    finished = sl("membership_88")
    finished["data"].update(currently_on_cadence=False, current_state="completed")
    router = ProviderRouter([Route("GET", "/v2/cadence_memberships/88", body=finished)])
    router.install(monkeypatch)
    before_write = Mock()

    result = SalesloftWriter().write(
        context(before_write),
        record_type="CadenceMembership",
        operation="remove",
        record={"id": 88, "added_at": "2026-10-01T09:00:00.000000-04:00"},
        request_id="r",
    )

    assert result == {"id": "88", "removed": False, "current_state": "completed"}
    before_write.assert_not_called()
    assert len(router.requests) == 1


def test_person_update_stops_outreach_with_do_not_contact(monkeypatch, actions):
    router = ProviderRouter(
        [
            Route("GET", "/v2/people/17", body=sl("person_17")),
            Route("PUT", "/v2/people/17", body=sl("person_17_updated")),
        ]
    )
    router.install(monkeypatch)
    record = {"id": 17, "updated_at": "2026-10-10T11:15:00.123456-04:00", "do_not_contact": True}

    result = SalesloftWriter().write(
        context(), record_type="Person", operation="update", record=record, request_id="r"
    )

    assert result["id"] == "17" and result["do_not_contact"] is True
    assert body(router.requests[1]) == {"do_not_contact": True}


def test_person_create_failure_keeps_full_response(monkeypatch, actions):
    rejection = sl("error_validation")
    ProviderRouter(
        [Route("POST", PEOPLE, status=422, body=rejection, headers={"x-request-id": "req-422"})]
    ).install(monkeypatch)

    with pytest.raises(ConnectorWriteError) as caught:
        SalesloftWriter().write(
            context(),
            record_type="Person",
            operation="create",
            record={"email_address": "jordan@example.com"},
            request_id="r",
        )

    error = caught.value
    assert error.status_code == 422
    assert error.response == rejection
    assert error.provider_details == {"request_id": "req-422"}
    assert "email_address: has already been taken" in str(error)


def test_uncertain_network_failure_is_not_retried(monkeypatch, actions):
    import httpx

    attempts: list[int] = []

    def fail(request):
        attempts.append(1)
        raise httpx.ConnectError("reset", request=request)

    original = httpx.Client
    monkeypatch.setattr(
        "backend.core.connectors.providers.rest_api.httpx.Client",
        lambda **kwargs: original(transport=httpx.MockTransport(fail), **kwargs),
    )
    with pytest.raises(ConnectorWriteError, match="may or may not have been applied"):
        SalesloftWriter().write(
            context(),
            record_type="Person",
            operation="create",
            record={"email_address": "a@b.c"},
            request_id="r",
        )
    assert attempts == [1]
