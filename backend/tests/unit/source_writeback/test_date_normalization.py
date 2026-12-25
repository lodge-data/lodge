"""Calendar-date normalization across source write-back planning and Google Sheets writes."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

import pytest

from backend.core.calendar_dates import (
    calendar_date_iso,
    iso_date_to_sheets_serial,
    sheets_serial_to_iso_date,
)
from backend.core.connectors.providers.google_drive.sheets_cells import write_positional
from backend.core.connectors.providers.google_drive.sheets_writeback import (
    SHEETS_SCOPE,
    GoogleSheetsWriter,
    _entered,
)
from backend.core.connectors.writers import ConnectorWriteError
from backend.core.tables.ingestion.column_schema import (
    INTERNAL_ROW_ID_COLUMN,
    INTERNAL_ROW_SOURCES_COLUMN,
)
from backend.models.knowledge.entities import Entity
from backend.models.tables.source_writebacks import STATUS_WRITTEN
from backend.modules.ontology.entity_profiles.ownership import apply_action_writeback
from backend.modules.ontology.source_writeback.cells import same_value
from backend.modules.ontology.source_writeback.execute import SourceWritebackRefused
from backend.modules.ontology.source_writeback.holds import holds_of, set_hold
from backend.tests.support.connector_writer_fakes import Reply, stub_connection
from backend.tests.unit.source_writeback import sheet_world
from backend.tests.unit.source_writeback.sheet_world import World, sheet_world_fixture  # noqa: F401

MODULE = "backend.core.connectors.providers.google_drive.sheets_writeback"
SHEET = "/v4/spreadsheets/roster-1"
BATCH = "/v4/spreadsheets/roster-1:batchUpdate"
DATE_FORMAT = {"numberFormat": {"type": "DATE", "pattern": "mmm d, yyyy"}}
DATETIME_FORMAT = {"numberFormat": {"type": "DATE_TIME", "pattern": "yyyy-mm-dd hh:mm:ss"}}


def _date_cell(serial: int | float, shown: str, *, effective: bool = False) -> dict[str, Any]:
    fmt_key = "effectiveFormat" if effective else "userEnteredFormat"
    return {
        "formattedValue": shown,
        "userEnteredValue": {"numberValue": serial},
        fmt_key: DATE_FORMAT,
    }


def _sheet_row_payload(values: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "sheets": [
            {
                "properties": {"title": "Roster", "sheetId": 9},
                "data": [{"rowData": [{"values": values}]}],
            }
        ]
    }


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("2024-02-14", "2024-02-14"),
        (" 2024-02-14 ", "2024-02-14"),
        ("2024-02-14 00:00:00", "2024-02-14"),
        ("2024-02-14T00:00:00", "2024-02-14"),
        ("2024-02-14T00:00:00.000Z", "2024-02-14"),
        ("2024-02-14 00:00:00+00:00", "2024-02-14"),
        ("2024-02-14T00:00:00-0000", "2024-02-14"),
        (date(2024, 2, 14), "2024-02-14"),
        (datetime(2024, 2, 14, 0, 0, 0), "2024-02-14"),
        (datetime(2024, 2, 14, 0, 0, 0, tzinfo=timezone.utc), "2024-02-14"),
        ("2024-02-14 14:30:00", None),
        ("2024-02-14T00:00:01Z", None),
        ("2024-02-14T00:00:00+05:00", None),
        (datetime(2024, 2, 14, 14, 30), None),
        (datetime(2024, 2, 14, 0, 0, tzinfo=timezone(timedelta(hours=5))), None),
        ("2026-02-31", None),
        ("Feb 14, 2024", None),
        (45336, None),
        (True, None),
        (None, None),
    ],
)
def test_calendar_date_iso_accepts_only_unambiguous_calendar_dates(
    raw: Any, expected: str | None
) -> None:
    assert calendar_date_iso(raw) == expected


@pytest.mark.parametrize(
    ("serial", "iso"),
    [
        (37015, "2001-05-04"),
        (37516, "2002-09-17"),
        (45336, "2024-02-14"),
        (46377, "2026-12-21"),
    ],
)
def test_sheets_serial_round_trip_matches_google_sheets_epoch(serial: int, iso: str) -> None:
    assert sheets_serial_to_iso_date(serial) == iso
    assert sheets_serial_to_iso_date(float(serial)) == iso
    assert iso_date_to_sheets_serial(iso) == serial
    assert iso_date_to_sheets_serial(f"{iso} 00:00:00") == serial


@pytest.mark.parametrize("bad_serial", [37015.5, 0, -5, True, False, float("nan"), float("inf")])
def test_sheets_serial_rejects_fractional_and_invalid_values(bad_serial: Any) -> None:
    assert sheets_serial_to_iso_date(bad_serial) is None


def test_same_value_matches_iso_dates_and_midnight_timestamps_only() -> None:
    assert same_value("2024-02-14 00:00:00", "2024-02-14")
    assert same_value("2024-02-14T00:00:00", "2024-02-14")
    assert same_value("2024-02-14", date(2024, 2, 14))
    assert not same_value("2024-02-14 00:00:00", "2024-02-15")
    assert not same_value("2024-02-14 14:30:00", "2024-02-14")
    assert not same_value("Feb 14, 2024", "2024-02-14")


def test_same_value_matches_the_same_time_however_it_is_written() -> None:
    stored = "2027-01-06T07:00:00+00:00"
    assert same_value(stored, "2027-01-06 07:00:00")
    assert same_value("2027-01-06 07:00:00.000000", stored)
    assert same_value("2027-01-06T01:00:00-06:00", stored)
    assert not same_value(stored, "2027-01-06 07:00:01")
    assert not same_value(stored, "2027-01-06")
    assert not same_value(stored, "7:00")


def test_an_edit_is_not_held_when_the_source_already_has_that_time() -> None:
    entity = Entity(entity_type="job", canonical_name="Job 16", properties={})
    set_hold(
        entity,
        "start_date",
        baseline="2027-01-06 07:00:00",
        value="2027-01-06T07:00:00+00:00",
        written=True,
        mapping_id=uuid4(),
        value_type="string",
    )
    assert holds_of(entity.properties) == {}


def test_positional_write_matches_sheets_date_serial_and_writes_serial_number() -> None:
    sent: list[list[dict[str, Any]]] = []
    row = [
        {"formattedValue": "Nole Vanson"},
        _date_cell(37015, "May 4, 2001"),
    ]

    result = write_positional(
        {
            "spreadsheet_id": "1abc",
            "sheet": "Roster",
            "row": 4,
            "cells": {"B": "2026-12-21"},
            "expected": {"A": "Nole Vanson", "B": "2001-05-04 00:00:00"},
        },
        read_row=lambda _sheet, _row: _sheet_row_payload(row),
        batch=sent.append,
        entered=_entered,
    )

    assert result["previous"] == {"B": "2001-05-04"}
    assert sent[0][0]["updateCells"]["rows"] == [
        {"values": [{"userEnteredValue": {"numberValue": 46377}}]}
    ]


def test_positional_write_uses_effective_date_format_for_blank_and_text_cells() -> None:
    sent: list[list[dict[str, Any]]] = []
    row = [
        {"formattedValue": "Nole Vanson"},
        {"effectiveFormat": DATE_FORMAT},
        {"formattedValue": "2024-02-14", "userEnteredValue": {"stringValue": "2024-02-14"}},
    ]

    write_positional(
        {
            "spreadsheet_id": "1abc",
            "sheet": "Roster",
            "row": 4,
            "cells": {"B": "2026-12-21", "C": "2026-12-21"},
            "expected": {"A": "Nole Vanson", "B": "", "C": "2024-02-14 00:00:00"},
        },
        read_row=lambda _sheet, _row: _sheet_row_payload(row),
        batch=sent.append,
        entered=_entered,
    )

    assert [req["updateCells"]["rows"][0]["values"][0] for req in sent[0]] == [
        {"userEnteredValue": {"numberValue": 46377}},
        {"userEnteredValue": {"stringValue": "2026-12-21"}},
    ]


def test_positional_write_rejects_changed_fractional_numeric_and_exact_dates() -> None:
    # Changed date reports canonical ISO date in conflict details.
    with pytest.raises(ConnectorWriteError) as changed:
        write_positional(
            {
                "spreadsheet_id": "1abc",
                "sheet": "Roster",
                "row": 4,
                "cells": {"B": "2026-12-21"},
                "expected": {"A": "Nole Vanson", "B": "2001-05-05"},
            },
            read_row=lambda _s, _r: _sheet_row_payload(
                [{"formattedValue": "Nole Vanson"}, _date_cell(37015, "May 4, 2001")]
            ),
            batch=lambda _req: pytest.fail("must not write"),
            entered=_entered,
        )
    assert changed.value.status_code == 409
    assert changed.value.response == {
        "changed": {"B": {"expected": "2001-05-05", "current": "2001-05-04"}}
    }

    # Fractional DATE_TIME serial (noon) must not match midnight date.
    with pytest.raises(ConnectorWriteError):
        write_positional(
            {
                "spreadsheet_id": "1abc",
                "sheet": "Roster",
                "row": 4,
                "cells": {"B": "2026-12-21"},
                "expected": {"A": "Nole Vanson", "B": "2001-05-04 00:00:00"},
            },
            read_row=lambda _s, _r: _sheet_row_payload(
                [
                    {"formattedValue": "Nole Vanson"},
                    {
                        "formattedValue": "2001-05-04",
                        "userEnteredValue": {"numberValue": 37015.5},
                        "effectiveFormat": DATETIME_FORMAT,
                    },
                ]
            ),
            batch=lambda _req: pytest.fail("must not write"),
            entered=_entered,
        )

    # Plain number cell (no DATE format) must never be treated as a Sheets serial date.
    with pytest.raises(ConnectorWriteError):
        write_positional(
            {
                "spreadsheet_id": "1abc",
                "sheet": "Roster",
                "row": 4,
                "cells": {"B": "2026-12-21"},
                "expected": {"A": "Nole Vanson", "B": "2001-05-04"},
            },
            read_row=lambda _s, _r: _sheet_row_payload(
                [
                    {"formattedValue": "Nole Vanson"},
                    {"formattedValue": "37015", "userEnteredValue": {"numberValue": 37015}},
                ]
            ),
            batch=lambda _req: pytest.fail("must not write"),
            entered=_entered,
        )

    # Exact comparison preserves strict formatted-text matching.
    with pytest.raises(ConnectorWriteError) as exact_err:
        write_positional(
            {
                "spreadsheet_id": "1abc",
                "sheet": "Roster",
                "row": 4,
                "cells": {"B": "2026-12-21"},
                "expected": {"A": "Nole Vanson", "B": "2001-05-04"},
                "comparison": "exact",
            },
            read_row=lambda _s, _r: _sheet_row_payload(
                [{"formattedValue": "Nole Vanson"}, _date_cell(37015, "May 4, 2001")]
            ),
            batch=lambda _req: pytest.fail("must not write"),
            entered=_entered,
        )
    assert exact_err.value.response == {
        "changed": {"B": {"expected": "2001-05-04", "current": "May 4, 2001"}}
    }


def test_keyed_sheets_update_and_move_preserve_date_serial_and_format(
    monkeypatch: Any, writer_api: Any, write_context: Any
) -> None:
    stub_connection(monkeypatch, MODULE, {"refresh_token": "r", "granted_scopes": [SHEETS_SCOPE]})
    monkeypatch.setattr(f"{MODULE}.access_token_from_credentials", lambda spec, secrets: "ya29")
    active = {
        "properties": {"sheetId": 0, "title": "Active"},
        "data": [
            {
                "rowData": [
                    {
                        "values": [
                            {"formattedValue": "Site ID"},
                            {"formattedValue": "Inspected Date"},
                        ]
                    },
                    {
                        "values": [
                            {"formattedValue": "A1", "userEnteredValue": {"stringValue": "A1"}},
                            _date_cell(45336, "Feb 14, 2024"),
                        ]
                    },
                ]
            }
        ],
    }
    archived = {
        "properties": {"sheetId": 4, "title": "Archived"},
        "data": [
            {
                "rowData": [
                    {
                        "values": [
                            {"formattedValue": "Site ID"},
                            {"formattedValue": "Inspected Date"},
                        ]
                    }
                ]
            }
        ],
    }
    writer_api.on(
        "GET",
        SHEET,
        Reply(body={"sheets": [active]}),
        Reply(body={"sheets": [active, archived]}),
    )
    writer_api.on("POST", BATCH, Reply(body={"replies": [{}]}), Reply(body={"replies": [{}, {}]}))

    GoogleSheetsWriter().write(
        write_context,
        record_type="Row",
        operation="update",
        record={
            "spreadsheet_id": "roster-1",
            "sheet": "Active",
            "key_column": "Site ID",
            "key_value": "A1",
            "values": {"Inspected Date": "2026-04-15"},
            "expected": {"Site ID": "A1", "Inspected Date": "2024-02-14 00:00:00"},
        },
        request_id="r1",
    )
    assert writer_api.body(1)["requests"][0]["updateCells"]["rows"] == [
        {"values": [{"userEnteredValue": {"numberValue": 46127}}]}
    ]

    GoogleSheetsWriter().write(
        write_context,
        record_type="Row",
        operation="move",
        record={
            "spreadsheet_id": "roster-1",
            "sheet": "Active",
            "target_sheet": "Archived",
            "key_column": "Site ID",
            "key_value": "A1",
            "values": {"Inspected Date": "2026-04-15"},
            "expected": {"Site ID": "A1", "Inspected Date": "2024-02-14"},
        },
        request_id="r2",
    )
    append_values = writer_api.body(3)["requests"][0]["appendCells"]["rows"][0]["values"]
    assert append_values[1] == {
        "userEnteredValue": {"numberValue": 46127},
        "userEnteredFormat": DATE_FORMAT,
    }


@pytest.mark.usefixtures("native_scratch_for_small_tests")
def test_derived_date_column_writes_back_to_sheets_date_cell_without_value_map(
    world: World, monkeypatch: Any
) -> None:
    # Raw synced sheet row holds a midnight timestamp while the derived table
    # stores a plain ISO date and Google Sheets stores a formatted serial date.
    world.rows[world.sheet_table.id] = [
        world.sheet_row(3, ["A1", "Nole Vanson", "2024-02-14 00:00:00", "signed"]),
    ]
    derived = sheet_world.table(
        world.session,
        world.project,
        "RosterDerived",
        sheet_world.SHEET_COLUMNS,
        connector=None,
        source_path="transform://roster",
    )
    world.rows[derived.id] = [
        {
            INTERNAL_ROW_ID_COLUMN: "d1",
            INTERNAL_ROW_SOURCES_COLUMN: sheet_world.lineage((world.sheet_table, "r3")),
            "site_key": "A1",
            "name": "Nole Vanson",
            "stage": "2024-02-14",
            "notes": "signed",
        }
    ]
    mapping = sheet_world.mapping(world.session, world.project, derived)
    sheet_world.materialize(world, mapping)

    monkeypatch.setattr(
        world.sheet,
        "payload",
        lambda _row: {
            "sheets": [
                {
                    "properties": {"title": sheet_world.TAB, "sheetId": sheet_world.GID},
                    "data": [
                        {
                            "rowData": [
                                {
                                    "values": [
                                        {"formattedValue": "A1"},
                                        {"formattedValue": "Nole Vanson"},
                                        _date_cell(45336, "Feb 14, 2024"),
                                        {"formattedValue": "signed"},
                                    ]
                                }
                            ]
                        }
                    ],
                }
            ]
        },
    )

    apply_action_writeback(
        world.session,
        sheet_world.site(world, "Nole"),
        properties={"stage": "2026-04-15"},
        authority="system",
        actor_id=None,
        operation_run_id=None,
    )
    world.session.commit()

    assert [row.status for row in world.ledger()] == [STATUS_WRITTEN]
    assert world.sheet.batches[0][0]["updateCells"]["rows"] == [
        {"values": [{"userEnteredValue": {"numberValue": 46127}}]}
    ]


@pytest.mark.usefixtures("native_scratch_for_small_tests")
def test_derived_date_column_still_refuses_non_midnight_source_timestamp(world: World) -> None:
    world.rows[world.sheet_table.id] = [
        world.sheet_row(3, ["A1", "Nole Vanson", "2024-02-14 14:30:00", "signed"]),
    ]
    derived = sheet_world.table(
        world.session,
        world.project,
        "RosterDerived",
        sheet_world.SHEET_COLUMNS,
        connector=None,
        source_path="transform://roster",
    )
    world.rows[derived.id] = [
        {
            INTERNAL_ROW_ID_COLUMN: "d1",
            INTERNAL_ROW_SOURCES_COLUMN: sheet_world.lineage((world.sheet_table, "r3")),
            "site_key": "A1",
            "name": "Nole Vanson",
            "stage": "2024-02-14",
            "notes": "signed",
        }
    ]
    mapping = sheet_world.mapping(world.session, world.project, derived)
    sheet_world.materialize(world, mapping)

    with pytest.raises(SourceWritebackRefused, match="Declare how Lodge values map"):
        apply_action_writeback(
            world.session,
            sheet_world.site(world, "Nole"),
            properties={"stage": "2026-04-15"},
            authority="system",
            actor_id=None,
            operation_run_id=None,
        )
    world.session.rollback()
    assert world.sheet.batches == []
