"""Record-based addressers: synced rows become the writer's own update record."""

from __future__ import annotations

import json
import uuid
from types import SimpleNamespace
from typing import Any

import pytest

from backend.core.connectors.writers import ConnectorWriteError
from backend.modules.ontology.source_writeback.address_crm import (
    HubSpotAddresser,
    SalesloftAddresser,
)
from backend.modules.ontology.source_writeback.address_erp import (
    EpicorAddresser,
    ERPNextAddresser,
    NetSuiteAddresser,
)
from backend.modules.ontology.source_writeback.address_work import (
    AsanaAddresser,
    GoogleCalendarAddresser,
    QuoAddresser,
)
from backend.modules.ontology.source_writeback.addressing import (
    CellWrite,
    Unaddressable,
    addresser_for,
    row_addressable_connector_types,
)
from backend.modules.ontology.source_writeback.cells import SourceCell
from backend.modules.ontology.source_writeback.record_rows import SOURCE_JSON

CONNECTOR_ID = uuid.uuid4()
BAQ_URL = "https://erp.example.com/server/api/v2/odata/EPIC06/BaqSvc/OpenJobs/Data"
NETSUITE_URL = "https://123456.suitetalk.api.netsuite.com/services/rest/record/v1/purchaseOrder"


def _table(source_path: str) -> Any:
    return SimpleNamespace(
        id=uuid.uuid4(),
        source_path=source_path,
        display_name="Synced table",
        connector_config_id=CONNECTOR_ID,
    )


def _row(record: dict[str, Any] | None, **columns: Any) -> dict[str, Any]:
    row: dict[str, Any] = {"__row_id": "r1", **columns}
    if record is not None:
        row[SOURCE_JSON] = json.dumps(record)
    return row


def _writes(table: Any, row: dict[str, Any], values: dict[str, Any]) -> list[CellWrite]:
    columns = tuple(name for name in row if not name.startswith("__"))
    return [
        CellWrite(
            cell=SourceCell(table, None, row, column, columns),
            value=value,
            check=True,
        )
        for column, value in values.items()
    ]


def test_source_json_column_is_the_stored_sanitized_name() -> None:
    # The sync writes ``_lodge_source_json``; storage sanitizes the leading underscore away.
    assert SOURCE_JSON == "lodge_source_json"


def test_every_row_addressable_connector_is_registered() -> None:
    assert row_addressable_connector_types() == [
        "asana",
        "epicor",
        "erpnext",
        "google_calendar",
        "google_directory",
        "google_drive",
        "hubspot",
        "netsuite",
        "paperless_parts",
        "quo",
        "salesloft",
    ]


def test_message_senders_and_read_only_connectors_are_refused_with_a_reason() -> None:
    with pytest.raises(Unaddressable, match="send or create records"):
        addresser_for("slack")
    with pytest.raises(Unaddressable, match="read-only"):
        addresser_for("fred")


# HubSpot


def _hubspot(values: dict[str, Any], **extra: Any) -> tuple[Any, list[CellWrite]]:
    record = {
        "id": "501",
        "createdAt": "2026-01-01T00:00:00Z",
        "updatedAt": "2026-03-01T10:00:00Z",
        "lifecyclestage": "lead",
        "firstname": "Ada",
        **extra,
    }
    table = _table("hubspot:contacts")
    row = _row(
        record, id="501", updatedat=record["updatedAt"], lifecyclestage="lead", firstname="Ada"
    )
    return table, _writes(table, row, values)


def test_hubspot_update_names_the_record_its_version_and_the_exact_property() -> None:
    _table_, writes = _hubspot({"lifecyclestage": "customer"})
    call = HubSpotAddresser().address(None, writes)
    assert call.record_type == "Contact"
    assert call.operation == "update"
    assert call.record == {
        "id": "501",
        "updatedAt": "2026-03-01T10:00:00Z",
        "lifecyclestage": "customer",
    }
    assert call.fields == {"lifecyclestage": "lifecyclestage"}
    assert call.target_key == "Contact:501"
    assert call.connector_id == CONNECTOR_ID


def test_hubspot_camel_case_field_is_found_through_the_kept_record() -> None:
    record = {"id": "7", "updatedAt": "2026-03-01T10:00:00Z", "dealName": "Big"}
    table = _table("hubspot:deals")
    row = _row(record, dealname="Big")
    call = HubSpotAddresser().address(None, _writes(table, row, {"dealname": "Bigger"}))
    assert call.record_type == "Deal"
    assert call.record["dealName"] == "Bigger"
    assert call.fields == {"dealname": "dealName"}


def test_hubspot_refuses_fields_it_sets_itself() -> None:
    _table_, writes = _hubspot({"updatedat": "2027-01-01"})
    with pytest.raises(Unaddressable, match="sets 'updatedAt' itself"):
        HubSpotAddresser().address(None, writes)


def test_hubspot_refuses_a_column_that_matches_two_fields() -> None:
    record = {"id": "7", "updatedAt": "x", "Stage": "a", "stage": "b"}
    table = _table("hubspot:deals")
    row = _row(record, stage="b")
    with pytest.raises(Unaddressable, match="matches 2 fields"):
        HubSpotAddresser().address(None, _writes(table, row, {"stage": "c"}))


def test_hubspot_refuses_rows_without_the_kept_record_and_other_tables() -> None:
    table = _table("hubspot:contacts")
    with pytest.raises(Unaddressable, match="did not keep the complete HubSpot record"):
        HubSpotAddresser().address(
            None, _writes(table, _row(None, firstname="A"), {"firstname": "B"})
        )
    owners = _table("hubspot:owners")
    row = _row({"id": "1", "updatedAt": "x", "email": "a"}, email="a")
    with pytest.raises(Unaddressable, match="not a HubSpot contacts"):
        HubSpotAddresser().address(None, _writes(owners, row, {"email": "b"}))


def test_one_call_addresses_only_one_record() -> None:
    table, writes = _hubspot({"firstname": "B"})
    other_row = _row({"id": "9", "updatedAt": "x", "firstname": "C"}, firstname="C")
    other_row["__row_id"] = "r2"
    writes += _writes(table, other_row, {"firstname": "D"})
    with pytest.raises(Unaddressable, match="only one source record"):
        HubSpotAddresser().address(None, writes)


# Version conflicts (shared by every record writer)


def _refusal(status: int, response: Any) -> ConnectorWriteError:
    return ConnectorWriteError("changed", status_code=status, response=response)


def test_version_moved_with_written_field_unchanged_retries_with_new_version() -> None:
    _table_, writes = _hubspot({"lifecyclestage": "customer"})
    addresser = HubSpotAddresser()
    call = addresser.address(None, writes)
    conflict = addresser.conflict(
        _refusal(
            409,
            {
                "reviewed_version": "2026-03-01T10:00:00Z",
                "current_version": "2026-03-05T09:00:00Z",
                "current_values": {"lifecyclestage": "lead"},
            },
        ),
        call,
    )
    assert conflict is not None
    assert conflict.identity_changed is False
    assert conflict.current == {"lifecyclestage": "lead"}
    assert conflict.retry_record == {**call.record, "updatedAt": "2026-03-05T09:00:00Z"}


def test_version_moved_with_written_field_changed_reports_the_current_value() -> None:
    _table_, writes = _hubspot({"lifecyclestage": "customer"})
    addresser = HubSpotAddresser()
    call = addresser.address(None, writes)
    conflict = addresser.conflict(
        _refusal(
            409, {"current_version": "v2", "current_values": {"lifecyclestage": "opportunity"}}
        ),
        call,
    )
    assert conflict is not None
    assert conflict.current == {"lifecyclestage": "opportunity"}
    # The executor decides by policy; the addresser only offers the armed retry.
    assert conflict.retry_record is not None


def test_refusal_without_current_values_is_never_overwritten_blind() -> None:
    _table_, writes = _hubspot({"lifecyclestage": "customer"})
    addresser = HubSpotAddresser()
    call = addresser.address(None, writes)
    conflict = addresser.conflict(_refusal(409, {"current_version": "v2"}), call)
    assert conflict is not None
    assert conflict.identity_changed is True
    assert conflict.retry_record is None


def test_other_failures_are_not_conflicts() -> None:
    _table_, writes = _hubspot({"lifecyclestage": "customer"})
    addresser = HubSpotAddresser()
    call = addresser.address(None, writes)
    assert addresser.conflict(_refusal(403, {"current_version": "v2"}), call) is None
    assert addresser.conflict(_refusal(409, "text body"), call) is None


# Salesloft


def test_salesloft_person_update_uses_id_and_updated_at() -> None:
    record = {"id": 42, "updated_at": "2026-02-01T00:00:00Z", "title": "VP", "account": {"id": 1}}
    table = _table("salesloft:people")
    row = _row(record, id=42, title="VP", account='{"id": 1}')
    call = SalesloftAddresser().address(None, _writes(table, row, {"title": "CTO"}))
    assert call.record == {"id": "42", "updated_at": "2026-02-01T00:00:00Z", "title": "CTO"}
    assert call.record_type == "Person"
    with pytest.raises(Unaddressable, match="nested object"):
        SalesloftAddresser().address(None, _writes(table, row, {"account": "x"}))
    with pytest.raises(Unaddressable, match="not the Salesloft people table"):
        SalesloftAddresser().address(
            None, _writes(_table("salesloft:accounts"), row, {"title": "x"})
        )


# Asana


def _asana_row(**extra: Any) -> tuple[Any, dict[str, Any]]:
    record = {
        "gid": "1200",
        "modified_at": "2026-04-01T12:00:00.000Z",
        "name": "Ship",
        "notes": "",
        "due_on": "2026-05-01",
        "assignee": {"gid": "9"},
        **extra,
    }
    table = _table("https://app.asana.com/api/1.0/tasks")
    return table, _row(
        record, gid="1200", name="Ship", notes="", due_on="2026-05-01", assignee="{}"
    )


def test_asana_task_update_sets_name_notes_and_due_date() -> None:
    table, row = _asana_row()
    call = AsanaAddresser().address(
        None, _writes(table, row, {"name": "Ship it", "due_on": "2026-06-02", "notes": None})
    )
    assert call.record == {
        "task": "1200",
        "modified_at": "2026-04-01T12:00:00.000Z",
        "name": "Ship it",
        "due_on": "2026-06-02",
        "notes": "",
    }
    assert call.record_type == "Task"


def test_asana_refuses_other_fields_and_non_dates() -> None:
    table, row = _asana_row()
    with pytest.raises(Unaddressable, match="only name, notes, due_on"):
        AsanaAddresser().address(None, _writes(table, row, {"assignee": "me"}))
    with pytest.raises(Unaddressable, match="not one"):
        AsanaAddresser().address(None, _writes(table, row, {"due_on": "next week"}))


# Google Calendar


def test_calendar_event_update_never_emails_guests_and_conflicts_on_412() -> None:
    table = _table("google_calendar:events")
    row = _row(
        None,
        calendar_id="team@example.com",
        id="ev1",
        etag='"7"',
        summary="Sync",
        status="confirmed",
    )
    addresser = GoogleCalendarAddresser()
    call = addresser.address(None, _writes(table, row, {"summary": "Weekly sync"}))
    assert call.record == {
        "calendarId": "team@example.com",
        "eventId": "ev1",
        "etag": '"7"',
        "sendUpdates": "none",
        "summary": "Weekly sync",
    }
    conflict = addresser.conflict(
        _refusal(
            412, {"provider": {}, "current_version": '"8"', "current_values": {"summary": "Sync"}}
        ),
        call,
    )
    assert conflict is not None
    assert conflict.retry_record is not None and conflict.retry_record["etag"] == '"8"'
    gone = addresser.conflict(_refusal(412, {"provider": {}, "gone": True}), call)
    assert gone is not None and gone.identity_changed is True
    with pytest.raises(Unaddressable, match="only summary, description, location"):
        addresser.address(None, _writes(table, row, {"status": "cancelled"}))
    cancelled = {**row, "status": "cancelled"}
    with pytest.raises(Unaddressable, match="cancelled"):
        addresser.address(None, _writes(table, cancelled, {"summary": "x"}))


# Quo


def _quo_row() -> tuple[Any, dict[str, Any]]:
    record = {
        "taskId": "tk_1",
        "revision": "3",
        "title": "Call back",
        "description": "About the quote",
        "status": "open",
    }
    return _table("quo:tasks"), _row(
        record, taskid="tk_1", title="Call back", description="About the quote", status="open"
    )


def test_quo_title_edit_resends_the_description_as_read() -> None:
    table, row = _quo_row()
    addresser = QuoAddresser()
    call = addresser.address(None, _writes(table, row, {"title": "Call back today"}))
    assert call.record == {
        "taskId": "tk_1",
        "revision": "3",
        "title": "Call back today",
        "description": "About the quote",
    }
    # Someone changed the description elsewhere: resending it would undo that.
    conflict = addresser.conflict(
        _refusal(
            409,
            {
                "current_version": "4",
                "current_values": {"title": "Call back", "description": "New notes"},
            },
        ),
        call,
    )
    assert conflict is not None
    assert conflict.retry_record is None
    assert conflict.identity_changed is True


def test_quo_status_is_written_alone_and_only_open_or_completed() -> None:
    table, row = _quo_row()
    addresser = QuoAddresser()
    call = addresser.address(None, _writes(table, row, {"status": "completed"}))
    assert call.record == {"taskId": "tk_1", "revision": "3", "status": "completed"}
    with pytest.raises(Unaddressable, match="open or completed"):
        addresser.address(None, _writes(table, row, {"status": "snoozed"}))
    with pytest.raises(Unaddressable, match="one at a time"):
        addresser.address(None, _writes(table, row, {"status": "completed", "title": "x"}))
    with pytest.raises(Unaddressable, match="needs a title"):
        addresser.address(None, _writes(table, row, {"title": " "}))


# Epicor and NetSuite (no conflict check)


class _Session:
    def __init__(self, config: dict[str, Any]) -> None:
        self.connector = SimpleNamespace(config_json=config)

    def get(self, model: Any, ident: Any) -> Any:
        assert ident == CONNECTOR_ID
        return self.connector


def test_epicor_row_update_uses_the_configured_keys_in_exact_case() -> None:
    record = {
        "JobHead_JobNum": "J-1",
        "JobHead_Plant": "MfgSys",
        "JobHead_ProdQty": 10,
        "RowMod": "",
    }
    table = _table(BAQ_URL)
    row = _row(record, jobhead_jobnum="J-1", jobhead_plant="MfgSys", jobhead_prodqty=10, rowmod="")
    session = _Session({"baq_url": BAQ_URL, "primary_keys": ["JobHead_JobNum", "JobHead_Plant"]})
    addresser = EpicorAddresser()
    call = addresser.address(session, _writes(table, row, {"jobhead_prodqty": 12}))
    assert call.record == {
        "row": {"JobHead_JobNum": "J-1", "JobHead_Plant": "MfgSys", "JobHead_ProdQty": 12}
    }
    assert addresser.conflict_checked is False
    assert addresser.conflict(_refusal(409, {"current_version": "x"}), call) is None
    with pytest.raises(Unaddressable, match="identifies or tracks"):
        addresser.address(session, _writes(table, row, {"jobhead_jobnum": "J-2"}))
    with pytest.raises(Unaddressable, match="identifies or tracks"):
        addresser.address(session, _writes(table, row, {"rowmod": "U"}))
    with pytest.raises(Unaddressable, match="key columns"):
        addresser.address(_Session({}), _writes(table, row, {"jobhead_prodqty": 12}))


def test_netsuite_writes_only_the_memo() -> None:
    record = {"id": "880", "memo": "old", "tranId": "PO-1"}
    table = _table(NETSUITE_URL)
    row = _row(record, id="880", memo="old", tranid="PO-1")
    addresser = NetSuiteAddresser()
    call = addresser.address(None, _writes(table, row, {"memo": "rush"}))
    assert call.record == {"id": "880", "memo": "rush"}
    assert addresser.conflict_checked is False
    with pytest.raises(Unaddressable, match="only a purchase order's memo"):
        addresser.address(None, _writes(table, row, {"tranid": "PO-2"}))


# ERPNext

ERPNEXT = "https://erp.example.com/api/resource/"
ERPNEXT_SITE = _Session({"site_url": "https://erp.example.com"})


def test_erpnext_edit_names_the_record_and_the_version_lodge_read() -> None:
    record = {"name": "PO-1", "modified": "2026-12-22 09:00:00", "schedule_date": "2026-12-28"}
    row = _row(record, name="PO-1", schedule_date="2026-12-28", modified=record["modified"])
    table = _table(ERPNEXT + "Purchase%20Order")
    addresser = ERPNextAddresser()
    call = addresser.address(ERPNEXT_SITE, _writes(table, row, {"schedule_date": "2027-01-04"}))
    assert call.record == {
        "doctype": "Purchase Order",
        "name": "PO-1",
        "values": {"schedule_date": "2027-01-04"},
        "modified": "2026-12-22 09:00:00",
    }
    assert call.locations == {"schedule_date": "ERPNext Purchase Order PO-1, schedule_date"}
    conflict = addresser.conflict(
        _refusal(409, {"current_version": "later", "current_values": {"schedule_date": "x"}}), call
    )
    assert conflict is not None
    assert conflict.current == {"schedule_date": "x"}
    assert conflict.retry_record == {**call.record, "modified": "later"}
    with pytest.raises(Unaddressable, match="sets 'modified' itself"):
        addresser.address(ERPNEXT_SITE, _writes(table, row, {"modified": "now"}))
    with pytest.raises(Unaddressable, match="not a table of ERPNext records"):
        addresser.address(ERPNEXT_SITE, _writes(_table("elsewhere"), row, {"schedule_date": "x"}))
    moved = _Session({"site_url": "https://live.example.com"})
    with pytest.raises(Unaddressable, match="different ERPNext site"):
        addresser.address(moved, _writes(table, row, {"schedule_date": "x"}))


def test_erpnext_line_edit_goes_through_its_document() -> None:
    record = {
        "name": "r2",
        "parent": "PO-1",
        "parentfield": "items",
        "idx": 2,
        "modified": "2026-12-22 09:00:00",
        "qty": 4.0,
    }
    table = _table(ERPNEXT + "Purchase%20Order/Purchase%20Order%20Item")
    call = ERPNextAddresser().address(
        ERPNEXT_SITE, _writes(table, _row(record, qty=4.0), {"qty": 6})
    )
    assert call.record == {
        "doctype": "Purchase Order",
        "name": "PO-1",
        "values": {"qty": 6},
        "modified": "2026-12-22 09:00:00",
        "line": "r2",
        "line_table": "items",
    }
    assert call.target_key == "Purchase Order Item:r2"
    assert call.locations == {"qty": "ERPNext Purchase Order PO-1, line 2, qty"}
