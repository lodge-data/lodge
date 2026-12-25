"""HubSpot reads and writes against recorded-shape API responses."""

import asyncio
import json
from unittest.mock import Mock

import pytest

from backend.core.connectors.providers.hubspot.writeback import HubSpotWriter
from backend.core.connectors.providers.rest_api import ProviderApiError, categorize
from backend.core.connectors.runtime import SyncCancelledError
from backend.core.connectors.sources.base import SyncMode
from backend.core.connectors.sources.errors import ConnectorErrorKind
from backend.core.connectors.sources.hubspot import HubSpotSource
from backend.core.connectors.writers import ConnectorWriteError, WriteContext, get_writer
from backend.tests.unit.misc._http_json_test_helpers import drain_stream
from backend.tests.unit.misc.rest_provider_fakes import (
    ProviderRouter,
    Route,
    body,
    fixture,
    no_param,
    param,
)

CONTACTS = "/crm/v3/objects/contacts"
BATCH_READ = "/crm/v3/objects/contacts/batch/read"
PROPERTIES = "/crm/v3/properties/contacts"


def hub(name):
    return fixture("hubspot", name)


def source(objects=("contacts",)):
    source = HubSpotSource({"access_token": "token-1"}, {"objects": list(objects)})
    committed: list[tuple[str, list[dict]]] = []
    source.sync.commit = lambda stream, label, rows: committed.append((stream, list(rows)))
    return source, committed


def contact_routes():
    return [
        Route("GET", PROPERTIES, body=hub("contact_properties")),
        Route("GET", CONTACTS, body=hub("contacts_list_page_1"), when=no_param("after")),
        Route("POST", BATCH_READ, body=hub("contacts_batch_read_page_1")),
        Route(
            "GET",
            "/crm/v4/objects/contacts/101/associations/companies",
            body=hub("contact_101_company_associations"),
            when=param("after", "MTAx"),
        ),
        Route("GET", CONTACTS, body=hub("contacts_list_page_2"), when=param("after", "103")),
        Route("POST", BATCH_READ, body=hub("contacts_batch_read_page_2")),
    ]


def test_contacts_read_every_page_with_all_properties_and_complete_associations(monkeypatch):
    router = ProviderRouter(contact_routes())
    router.install(monkeypatch)
    hubspot, committed = source()

    records = asyncio.run(drain_stream(hubspot.streams()[0], SyncMode.FULL_REFRESH))

    assert len(records) == 3
    assert router.routes == []
    first_batch = body(router.sent("POST", BATCH_READ)[0])
    assert first_batch["properties"] == [
        "email",
        "firstname",
        "lastname",
        "lifecyclestage",
        "sport",
    ]
    assert first_batch["inputs"] == [{"id": "101"}, {"id": "102"}]
    listing = router.sent("GET", CONTACTS)[0]
    assert listing.url.params["limit"] == "100"
    assert listing.url.params["associations"] == "companies,deals"
    assert listing.headers["Authorization"] == "Bearer token-1"
    [(stream, rows)] = committed
    assert stream == "contacts"
    by_id = {row["id"]: row for row in rows}
    assert by_id["101"]["firstname"] == "Jordan"
    assert by_id["101"]["sport"] == "Basketball"
    assert json.loads(by_id["101"]["associations"]) == {
        "companies": ["501", "502", "503"],
        "deals": [],
    }
    assert json.loads(by_id["103"]["associations"])["deals"] == ["901"]
    complete = json.loads(by_id["102"]["_lodge_source_json"])
    assert complete["lifecyclestage"] == "lead" and complete["updatedAt"].startswith("2026-10-02")


def test_owners_include_archived_owners(monkeypatch):
    router = ProviderRouter(
        [
            Route(
                "GET", "/crm/v3/owners", body=hub("owners_active"), when=param("archived", "false")
            ),
            Route(
                "GET", "/crm/v3/owners", body=hub("owners_archived"), when=param("archived", "true")
            ),
        ]
    )
    router.install(monkeypatch)
    hubspot, committed = source(("owners",))

    asyncio.run(drain_stream(hubspot.streams()[0], SyncMode.FULL_REFRESH))

    rows = committed[0][1]
    assert [row["id"] for row in rows] == ["77", "78"]
    assert json.loads(rows[0]["teams"])[0]["name"] == "Football"


def test_batch_read_that_omits_listed_records_fails_instead_of_dropping(monkeypatch):
    routes = contact_routes()[:2] + [
        Route("POST", BATCH_READ, status=207, body=hub("contacts_batch_read_partial"))
    ]
    ProviderRouter(routes).install(monkeypatch)
    hubspot, committed = source()

    with pytest.raises(ProviderApiError, match="could not read every listed contacts"):
        asyncio.run(drain_stream(hubspot.streams()[0], SyncMode.FULL_REFRESH))
    assert committed == []


def test_rate_limit_waits_for_retry_after_then_continues(monkeypatch):
    limited = Route(
        "GET",
        PROPERTIES,
        status=429,
        body=hub("error_rate_limit"),
        headers={"Retry-After": "0"},
    )
    router = ProviderRouter([limited, *contact_routes()])
    router.install(monkeypatch)
    hubspot, _ = source()

    assert len(asyncio.run(drain_stream(hubspot.streams()[0], SyncMode.FULL_REFRESH))) == 3
    assert len(router.sent("GET", PROPERTIES)) == 2


def test_persistent_rate_limit_is_classified_with_its_wait(monkeypatch):
    limited = [
        Route(
            "GET",
            PROPERTIES,
            status=429,
            body=hub("error_rate_limit"),
            headers={"Retry-After": "0", "X-HubSpot-Correlation-Id": "corr-429"},
        )
        for _ in range(5)
    ]
    ProviderRouter(limited).install(monkeypatch)
    hubspot, _ = source()

    with pytest.raises(ProviderApiError) as caught:
        asyncio.run(drain_stream(hubspot.streams()[0], SyncMode.FULL_REFRESH))

    assert caught.value.status_code == 429
    assert caught.value.request_id == "corr-429"
    error = HubSpotSource.categorize_error(caught.value)
    assert error.kind == ConnectorErrorKind.RATE_LIMITED
    assert error.retry_after == 0


def test_cancellation_stops_at_the_next_page_boundary(monkeypatch):
    router = ProviderRouter(contact_routes())
    router.install(monkeypatch)
    hubspot, committed = source()
    pages_seen = []
    hubspot.set_cancel_checker(lambda: len(pages_seen) > 0)

    async def read_until_cancelled():
        async for _record in hubspot.streams()[0].read_records(SyncMode.FULL_REFRESH):
            pages_seen.append(1)

    with pytest.raises(SyncCancelledError):
        asyncio.run(read_until_cancelled())
    assert len(router.sent("GET", CONTACTS)) == 1
    assert len(router.sent("POST", BATCH_READ)) == 1
    assert committed == []


@pytest.mark.parametrize(
    ("status", "kind"),
    [
        (401, ConnectorErrorKind.AUTH_REVOKED),
        (403, ConnectorErrorKind.PERMISSION_DRIFT),
        (400, ConnectorErrorKind.CONFIG_INVALID),
        (404, ConnectorErrorKind.CONFIG_INVALID),
        (502, ConnectorErrorKind.UPSTREAM_5XX),
    ],
)
def test_provider_failures_are_classified_honestly(status, kind):
    error = ProviderApiError("x", provider="hubspot", status_code=status)
    assert categorize(error).kind == kind


def test_check_connection_identifies_the_portal(monkeypatch):
    ProviderRouter([Route("GET", "/account-info/v3/details", body=hub("account_details"))]).install(
        monkeypatch
    )
    assert HubSpotSource({"access_token": "token-1"}, {}).check_connection() == (True, None)


def test_check_connection_reports_the_provider_refusal(monkeypatch):
    ProviderRouter(
        [
            Route(
                "GET",
                "/account-info/v3/details",
                status=401,
                body={"status": "error", "message": "Authentication credentials not found."},
            )
        ]
    ).install(monkeypatch)
    ok, reason = HubSpotSource({"access_token": "expired"}, {}).check_connection()
    assert not ok and "HTTP 401" in reason and "Authentication credentials not found" in reason


def test_unknown_record_type_is_rejected():
    with pytest.raises(ValueError, match="supported HubSpot record types"):
        HubSpotSource({}, {"objects": ["tickets"]})


# Writer


def context(before_write=None):
    import uuid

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

    def reader(_api, _context):
        return lambda action: seen.append(action) or "write-token"

    monkeypatch.setattr("backend.core.connectors.providers.rest_api.writer_token_reader", reader)
    return seen


def test_writer_contract_exposes_record_types():
    writer = get_writer("hubspot")
    assert isinstance(writer, HubSpotWriter)
    kinds = {kind.name: kind for kind in writer.record_types}
    assert set(kinds) == {"Contact", "Company", "Deal", "Note"}
    assert kinds["Note"].operations == ("create",)
    assert kinds["Deal"].operations == ("create", "update")
    assert kinds["Contact"].output_fields == ("id", "updatedAt")


@pytest.mark.parametrize(
    ("record_type", "operation", "record", "message"),
    [
        ("Contact", "create", {"id": "1", "email": "a@b.c"}, "must not include"),
        ("Contact", "update", {"id": "1", "email": "a@b.c"}, "updatedAt"),
        ("Contact", "update", {"id": "abc", "updatedAt": "t", "email": "a"}, "digits"),
        ("Contact", "update", {"id": "1", "updatedAt": "t"}, "at least one property"),
        ("Deal", "create", {"dealname": {"nested": True}}, "must be text"),
        ("Note", "create", {"hs_note_body": "x", "contact_id": "1"}, "hs_timestamp"),
        (
            "Note",
            "create",
            {"hs_note_body": "x", "hs_timestamp": "2026-10-19T15:00:00Z"},
            "contact_id",
        ),
        ("Note", "create", {"hs_timestamp": "t", "deal_id": ["9", "x"]}, "deal_id must be"),
    ],
)
def test_writer_rejects_records_hubspot_would_refuse(record_type, operation, record, message):
    with pytest.raises(ConnectorWriteError, match=message):
        HubSpotWriter().validate(record_type, operation, record)


def test_receipt_key_includes_reviewed_updated_at_for_updates():
    writer = HubSpotWriter()
    record = {"id": "1", "updatedAt": "2026-10-01T09:30:00.000Z", "email": "a"}
    assert (
        writer.receipt_key(record_type="Contact", operation="update", record=record, target_key="t")
        == "t:2026-10-01T09:30:00.000Z"
    )
    assert (
        writer.receipt_key(record_type="Contact", operation="create", record={}, target_key="t")
        == "t"
    )


def test_note_creates_are_keyed_per_run_so_one_contact_gets_many_notes():
    writer = HubSpotWriter()
    note = {"hs_timestamp": "t", "contact_id": "1"}
    first = writer.receipt_key(
        record_type="Note", operation="create", record=note, target_key="t", request_key="run-1"
    )
    second = writer.receipt_key(
        record_type="Note", operation="create", record=note, target_key="t", request_key="run-2"
    )
    assert (first, second) == ("t:run-1", "t:run-2")
    contact = writer.receipt_key(
        record_type="Contact", operation="create", record={}, target_key="t", request_key="run-1"
    )
    assert contact == "t"


def test_account_identity_is_the_portal(monkeypatch, actions):
    ProviderRouter([Route("GET", "/account-info/v3/details", body=hub("account_details"))]).install(
        monkeypatch
    )
    assert HubSpotWriter().account_identity(context()) == "hubspot:24681357"


def test_note_create_sends_hubspot_defined_associations(monkeypatch, actions):
    router = ProviderRouter(
        [Route("POST", "/crm/v3/objects/notes", status=201, body=hub("note_created"))]
    )
    router.install(monkeypatch)
    before_write = Mock()
    record = {
        "hs_note_body": "Called about the contract renewal.",
        "hs_timestamp": "2026-10-19T15:00:00Z",
        "contact_id": "101",
        "deal_id": ["901", 902],
    }

    result = HubSpotWriter().write(
        context(before_write), record_type="Note", operation="create", record=record, request_id="r"
    )

    assert result["id"] == "3001"
    before_write.assert_called_once()
    sent = body(router.requests[0])
    assert sent["properties"] == {
        "hs_note_body": "Called about the contract renewal.",
        "hs_timestamp": "2026-10-19T15:00:00Z",
    }
    assert [(a["to"]["id"], a["types"][0]["associationTypeId"]) for a in sent["associations"]] == [
        ("101", 202),
        ("901", 214),
        ("902", 214),
    ]
    assert actions == ["hubspot.Note.create"]


def test_update_checks_the_reviewed_version_then_patches(monkeypatch, actions):
    router = ProviderRouter(
        [
            Route("GET", "/crm/v3/objects/contacts/101", body=hub("contact_101")),
            Route(
                "PATCH",
                "/crm/v3/objects/contacts/101",
                body={**hub("contact_101"), "updatedAt": "2026-10-19T15:20:00.000Z"},
            ),
        ]
    )
    router.install(monkeypatch)
    order: list[str] = []
    before_write = Mock(
        side_effect=lambda: order.append(f"check after {len(router.requests)} requests")
    )
    record = {"id": "101", "updatedAt": "2026-10-01T09:30:00Z", "lifecyclestage": "customer"}

    result = HubSpotWriter().write(
        context(before_write),
        record_type="Contact",
        operation="update",
        record=record,
        request_id="r",
    )

    assert result["updatedAt"] == "2026-10-19T15:20:00.000Z"
    assert body(router.requests[1]) == {"properties": {"lifecyclestage": "customer"}}
    assert order == ["check after 1 requests"]


def test_stale_update_is_refused_without_writing(monkeypatch, actions):
    router = ProviderRouter([Route("GET", "/crm/v3/objects/contacts/101", body=hub("contact_101"))])
    router.install(monkeypatch)
    record = {"id": "101", "updatedAt": "2026-09-30T00:00:00Z", "lifecyclestage": "customer"}

    with pytest.raises(ConnectorWriteError, match="changed after it was reviewed") as caught:
        HubSpotWriter().write(
            context(), record_type="Contact", operation="update", record=record, request_id="r"
        )

    assert caught.value.status_code == 409
    assert [r.method for r in router.requests] == ["GET"]


def test_write_failure_keeps_full_response_and_correlation_id(monkeypatch, actions):
    rejection = hub("error_validation")
    ProviderRouter([Route("POST", "/crm/v3/objects/contacts", status=400, body=rejection)]).install(
        monkeypatch
    )

    with pytest.raises(ConnectorWriteError) as caught:
        HubSpotWriter().write(
            context(),
            record_type="Contact",
            operation="create",
            record={"favorite_sport": "x"},
            request_id="r",
        )

    error = caught.value
    assert error.status_code == 400
    assert error.response == rejection
    assert error.provider_details == {"request_id": rejection["correlationId"]}
    assert 'Property "favorite_sport" does not exist' in str(error)
    assert rejection["correlationId"] in str(error)


def test_write_is_sent_once_even_when_rate_limited(monkeypatch, actions):
    router = ProviderRouter(
        [
            Route(
                "POST",
                "/crm/v3/objects/contacts",
                status=429,
                body=hub("error_rate_limit"),
                headers={"Retry-After": "0"},
            )
        ]
    )
    router.install(monkeypatch)

    with pytest.raises(ConnectorWriteError) as caught:
        HubSpotWriter().write(
            context(),
            record_type="Contact",
            operation="create",
            record={"email": "a@b.c"},
            request_id="r",
        )

    assert caught.value.status_code == 429
    assert len(router.requests) == 1
