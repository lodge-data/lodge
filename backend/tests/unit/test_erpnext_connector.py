"""ERPNext reads by record ID and writes without overwriting a newer change."""

import json
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit

import pytest
from lodge_egress import FetchResult

from backend.core.connectors.providers import erpnext_writeback
from backend.core.connectors.sources import SourceRegistry
from backend.core.connectors.sources.erpnext import FIRST_PAGE_SIZE, PAGE_SIZE, record_type_of
from backend.core.connectors.sources.manufacturing_api import ManufacturingApiError
from backend.core.connectors.writers import (
    ConnectorWriteCancelled,
    ConnectorWriteError,
    get_writer,
)
from backend.core.connectors.writers.connection import WriteConnection

SITE = "https://erp.example.com"
LINES = "Purchase Order > Purchase Order Item"
CONFIG = {"site_url": SITE, "record_types": ["Purchase Order", LINES]}
WRITABLE = {**CONFIG, "record_types": ["Purchase Order", "Stock Reconciliation"]}
KEYS = {"api_key": "key", "api_secret": "unit-test"}
ORDER_URL = f"{SITE}/api/resource/Purchase%20Order/PO%2F1"


def source(**config):
    return SourceRegistry.get("erpnext")(KEYS, {**CONFIG, **config})


def order(**changes):
    return {
        "name": "PO/1",
        "modified": "2026-12-22 09:00:00.000001",
        "docstatus": 1,
        "remarks": "old",
        "items": [
            {"name": "r1", "modified": "2026-12-22 09:00:00.000001", "qty": 4.0, "rate": 2.5},
            {"name": "r2", "modified": "2026-12-22 09:00:00.000001", "qty": 9.0, "rate": 1.0},
        ],
        **changes,
    }


def query_of(url):
    return {key: value[0] for key, value in parse_qs(urlsplit(url).query).items()}


@pytest.mark.asyncio
async def test_reads_on_from_the_last_name_until_an_empty_page(monkeypatch):
    src = source()
    get = Mock(
        side_effect=[
            {"data": [{"name": "A"}, {"name": "B"}]},
            {"data": [{"name": "C"}]},
            {"data": []},
        ]
    )
    monkeypatch.setattr(src.api, "get", get)
    assert [row["name"] async for row in src.records("Purchase Order")] == ["A", "B", "C"]
    queries = [query_of(call.args[0]) for call in get.call_args_list]
    assert [json.loads(query["filters"]) for query in queries] == [
        [],
        [["Purchase Order", "name", ">", "B"]],
        [["Purchase Order", "name", ">", "C"]],
    ]
    sizes = [int(query["limit_page_length"]) for query in queries]
    assert sizes == [FIRST_PAGE_SIZE, PAGE_SIZE, PAGE_SIZE]


@pytest.mark.asyncio
async def test_lines_are_read_through_their_own_document_type(monkeypatch):
    src = source()
    get = Mock(return_value={"data": []})
    monkeypatch.setattr(src.api, "get", get)
    assert [row async for row in src.records(LINES)] == []
    url = get.call_args.args[0]
    assert urlsplit(url).path == "/api/resource/Purchase%20Order%20Item"
    assert query_of(url)["parent"] == "Purchase Order"
    assert json.loads(query_of(url)["filters"]) == [
        ["Purchase Order Item", "parenttype", "=", "Purchase Order"]
    ]


@pytest.mark.asyncio
async def test_a_repeated_record_stops_the_sync(monkeypatch):
    src = source()
    monkeypatch.setattr(src.api, "get", Mock(return_value={"data": [{"name": "A"}]}))
    with pytest.raises(ManufacturingApiError, match="repeated"):
        [row async for row in src.records("Purchase Order")]


@pytest.mark.parametrize(
    ("status", "message"),
    [(401, "did not accept"), (403, "cannot read Purchase Order"), (404, "no record type")],
)
def test_connection_check_says_what_to_fix(monkeypatch, status, message):
    src = source()
    monkeypatch.setattr(src.api, "get", Mock(side_effect=ManufacturingApiError("x", status=status)))
    ok, reason = src.check_connection()
    assert not ok and message in reason


@pytest.mark.asyncio
async def test_sync_errors_keep_their_status_for_retries(monkeypatch):
    src = source()
    error = ManufacturingApiError("busy", status=429, retry_after=7)
    monkeypatch.setattr(src.api, "get", Mock(side_effect=error))
    with pytest.raises(ManufacturingApiError) as caught:
        [row async for row in src.records("Purchase Order")]
    assert (caught.value.status, caught.value.retry_after) == (429, 7)


@pytest.mark.parametrize(
    "config",
    [
        {"site_url": "http://erp.example.com"},
        {"site_url": SITE + "/app/home"},
        {"record_types": []},
        {"record_types": ["Item", "Item"]},
        {"record_types": ["../method/frappe"]},
        {"record_types": ["Purchase Order/PO-1"]},
        {"record_types": ["A > B > C"]},
        {"record_types": "Item"},
    ],
)
def test_unusable_settings_are_refused(config):
    with pytest.raises(ValueError):
        source(**config)


def test_credentials_stay_on_the_site():
    api = source().api
    assert not api.authorizes("https://evil.example.com/api/resource/Item")
    assert not api.authorizes(f"{SITE}/api/method/frappe.client.delete")


@pytest.mark.parametrize("name", CONFIG["record_types"])
def test_a_synced_table_knows_its_record_type(name):
    parent, _, line = name.partition(" > ")
    assert record_type_of(source().source_path(name)) == tuple(filter(None, (parent, line)))


def test_other_tables_are_not_erpnext_records():
    assert record_type_of("hubspot:contacts") is None
    assert record_type_of(f"{SITE}/api/method/x") is None


# Writes


@pytest.fixture
def erp(monkeypatch):
    """A site holding one order; returns (writer, state, sent requests)."""
    monkeypatch.setattr(
        erpnext_writeback,
        "write_connection",
        Mock(return_value=WriteConnection(WRITABLE, KEYS, False)),
    )
    state = {"order": order(), "reply": None}
    sent = []

    def read(self, url):
        assert url == ORDER_URL
        if isinstance(state["order"], Exception):
            raise state["order"]
        return {"data": json.loads(json.dumps(state["order"]))}

    def fetch(url, **kwargs):
        body = json.loads(kwargs["body"])["data"]
        sent.append((kwargs["method"], url, body))
        status, payload = state["reply"] or (
            200,
            {"data": {"name": "PO/1", "docstatus": 0, **body}},
        )
        return FetchResult(status, url, {}, json.dumps(payload).encode())

    monkeypatch.setattr(erpnext_writeback.ReadOnlyApi, "get", read)
    monkeypatch.setattr("backend.core.connectors.writers.tenant_http.fetch", fetch)
    return get_writer("erpnext"), state, sent


def run(writer, context, operation, record):
    writer.validate("Document", operation, record)
    return writer.write(
        context, record_type="Document", operation=operation, record=record, request_id="r"
    )


def update(**changes):
    return {"doctype": "Purchase Order", "name": "PO/1", "values": {"remarks": "new"}, **changes}


def test_update_sends_the_time_the_record_was_read(erp, write_context, write_events):
    writer, _, sent = erp
    result = run(writer, write_context, "update", update())
    assert sent == [
        ("PUT", ORDER_URL, {"remarks": "new", "modified": "2026-12-22 09:00:00.000001"})
    ]
    assert result["name"] == "PO/1"
    assert write_events == ["before_write"]


def test_changing_one_line_sends_every_other_line_back_unchanged(erp, write_context):
    writer, state, sent = erp
    run(
        writer,
        write_context,
        "update",
        update(
            values={"qty": 6}, line="r2", line_table="items", modified=state["order"]["modified"]
        ),
    )
    first, second = state["order"]["items"]
    assert sent[0][2]["items"] == [first, {**second, "qty": 6}]


def test_a_newer_change_in_erpnext_is_never_overwritten(erp, write_context):
    writer, _, sent = erp
    with pytest.raises(ConnectorWriteError) as caught:
        run(writer, write_context, "update", update(modified="2026-12-22 08:00:00"))
    assert caught.value.status_code == 409
    assert caught.value.response == {
        "current_version": "2026-12-22 09:00:00.000001",
        "current_values": {"remarks": "old"},
    }
    assert caught.value.provider_details["definitely_not_sent"] is True
    assert sent == []


@pytest.mark.parametrize(
    ("state_order", "record"),
    [
        (ManufacturingApiError("x", status=404), update()),
        (order(items=[]), update(values={"qty": 6}, line="r2", line_table="items")),
    ],
)
def test_a_deleted_record_or_line_is_reported_as_gone(erp, write_context, state_order, record):
    writer, state, sent = erp
    state["order"] = state_order
    with pytest.raises(ConnectorWriteError) as caught:
        run(writer, write_context, "update", record)
    assert caught.value.status_code == 409 and caught.value.response == {"gone": True}
    assert sent == []


def test_an_empty_field_can_be_filled(erp, write_context):
    # ERPNext leaves empty fields out of the document it returns.
    writer, _, sent = erp
    run(writer, write_context, "update", update(values={"terms": "Net 30"}))
    assert sent[0][2]["terms"] == "Net 30"


STOCK_COUNT = {
    "doctype": "Stock Reconciliation",
    "values": {"purpose": "Count", "items": [{"item_code": "A", "qty": 1}]},
}


def test_a_new_record_is_saved_then_submitted(erp, write_context):
    writer, _, sent = erp
    assert run(writer, write_context, "submit", STOCK_COUNT)["docstatus"] == 1
    url = f"{SITE}/api/resource/Stock%20Reconciliation"
    assert [(method, target) for method, target, _ in sent] == [
        ("POST", url),
        ("PUT", f"{url}/PO%2F1"),
    ]
    assert "docstatus" not in sent[0][2]
    assert sent[1][2]["docstatus"] == 1


@pytest.mark.parametrize(
    "stopped",
    [
        ConnectorWriteError("No stock", provider_details={"definitely_not_sent": True}),
        ConnectorWriteCancelled("No stock"),
    ],
)
def test_a_draft_that_was_not_submitted_is_never_created_twice(
    erp, write_context, monkeypatch, stopped
):
    writer, _, _ = erp
    send = erpnext_writeback._send

    def stop_submit(context, method, *args):
        if method == "PUT":
            raise stopped
        return send(context, method, *args)

    monkeypatch.setattr(erpnext_writeback, "_send", stop_submit)
    with pytest.raises(ConnectorWriteError, match="PO/1 as a draft.*No stock") as caught:
        run(writer, write_context, "submit", STOCK_COUNT)
    assert not caught.value.provider_details.get("definitely_not_sent")


def test_an_existing_draft_can_be_submitted(erp, write_context):
    writer, state, sent = erp
    record = {"doctype": "Purchase Order", "name": "PO/1", "modified": state["order"]["modified"]}
    assert run(writer, write_context, "submit", record)["docstatus"] == 1
    assert sent == [("PUT", ORDER_URL, {"docstatus": 1, "modified": state["order"]["modified"]})]


def test_only_the_chosen_record_types_can_be_written(erp, write_context):
    writer, _, sent = erp
    record = {"doctype": "User", "values": {"email": "a@example.com"}}
    with pytest.raises(ConnectorWriteError, match="not set up for User") as caught:
        run(writer, write_context, "create", record)
    assert caught.value.provider_details["definitely_not_sent"] is True
    assert sent == []


def test_a_line_erpnext_removed_while_saving_is_not_reported_as_untouched(erp, write_context):
    writer, state, _ = erp
    state["reply"] = (200, {"data": order(items=[])})
    with pytest.raises(ConnectorWriteError, match="removed the line") as caught:
        run(
            writer,
            write_context,
            "update",
            update(values={"qty": 6}, line="r2", line_table="items"),
        )
    assert not caught.value.provider_details.get("definitely_not_sent")


def test_erpnext_refusals_show_its_own_words(erp, write_context):
    writer, state, _ = erp
    message = json.dumps([json.dumps({"message": "Not allowed to change <b>Qty</b> after submit"})])
    state["reply"] = (417, {"exc_type": "UpdateAfterSubmitError", "_server_messages": message})
    with pytest.raises(ConnectorWriteError, match="change Qty after submit") as caught:
        run(writer, write_context, "update", update())
    assert caught.value.provider_details["definitely_not_sent"] is True


def test_a_server_error_may_have_been_saved(erp, write_context):
    writer, state, _ = erp
    state["reply"] = (502, {})
    with pytest.raises(ConnectorWriteError) as caught:
        run(writer, write_context, "update", update())
    assert caught.value.provider_details["definitely_not_sent"] is False


def test_a_value_erpnext_quietly_ignored_is_a_failure(erp, write_context):
    writer, state, _ = erp
    state["reply"] = (200, {"data": order()})
    with pytest.raises(ConnectorWriteError, match="did not change remarks"):
        run(writer, write_context, "update", update())


@pytest.mark.parametrize(
    ("sent", "saved", "same"),
    [
        ("5", 5.0, True),
        ("2026-12-28", "2026-12-28 00:00:00", True),
        ("2026-12-28T00:00:00", "2026-12-28", True),
        (None, "", True),
        ("5", 6, False),
        ("2026-12-28", "2026-12-29", False),
        ("x", None, False),
    ],
)
def test_saved_values_are_compared_by_meaning(sent, saved, same):
    assert erpnext_writeback._same(sent, saved) is same


@pytest.mark.parametrize(
    ("sent", "stored"),
    [
        ("2027-01-06T07:00:00+00:00", "2027-01-06 07:00:00"),
        ("2027-01-06T07:00Z", "2027-01-06 07:00:00"),
        ("2027-01-06 07:00:00.250000", "2027-01-06 07:00:00.250000"),
        ("2027-01-06", "2027-01-06"),
        ("Call at 07:00Z", "Call at 07:00Z"),
    ],
)
def test_times_are_sent_as_erpnext_stores_them(sent, stored):
    lines = {"remarks": sent, "items": [{"schedule_date": sent, "qty": 2}]}
    assert erpnext_writeback._site_times(lines) == {
        "remarks": stored,
        "items": [{"schedule_date": stored, "qty": 2}],
    }


def test_an_update_sends_the_plain_time(erp, write_context):
    writer, _, sent = erp
    run(writer, write_context, "update", update(values={"remarks": "2027-01-06T07:00:00+00:00"}))
    assert sent[0][2]["remarks"] == "2027-01-06 07:00:00"


def test_a_time_in_another_zone_is_refused():
    record = update(values={"remarks": "2027-01-06T07:00:00-06:00"})
    with pytest.raises(ConnectorWriteError, match="without an offset"):
        get_writer("erpnext").validate("Document", "update", record)


@pytest.mark.parametrize(
    ("operation", "record"),
    [
        ("update", update(values={})),
        ("update", update(values={"docstatus": 2})),
        ("update", update(values={"items": []})),
        ("update", update(values={"a b": 1})),
        ("update", update(name="")),
        ("update", update(line="r1")),
        ("update", update(line="r1", line_table="../x")),
        ("update", update(doctype=LINES)),
        ("create", update()),
        ("create", {"doctype": "Item", "values": {"owner": "me"}}),
        ("create", {"doctype": "Item", "values": {"cmd": "frappe.client.submit"}}),
        ("create", {"doctype": "Item", "values": {"data": '{"docstatus": 2}'}}),
        ("create", {"doctype": "Item", "values": {"flags": {"ignore_permissions": 1}}}),
        ("create", {"doctype": "Item", "values": {"uoms": [{"uom": "Nos", "docstatus": 1}]}}),
        ("submit", {"doctype": "Item"}),
        ("submit", {"doctype": "Item", "name": "A", "values": {"item_name": "x"}}),
    ],
)
def test_records_erpnext_should_not_receive_are_refused(operation, record):
    with pytest.raises(ConnectorWriteError):
        get_writer("erpnext").validate("Document", operation, record)
