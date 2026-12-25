"""Write-back settings parsing and the positional Google Sheets cell update."""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from backend.core.connectors.providers.google_drive.sheets_cells import (
    column_index,
    column_letters,
    validate_positional,
    write_positional,
)
from backend.core.connectors.writers import ConnectorWriteError
from backend.modules.ontology.source_writeback.settings import (
    SourceWritebackSettingsError,
    parse_settings,
    settings_payload,
)


def test_empty_settings_refuse_conflicts() -> None:
    settings = parse_settings({})

    assert settings.conflict == "refuse"
    assert settings.for_property("stage").source_value("Logged") == (True, "Logged")


def test_a_declared_value_map_writes_its_source_form_and_reads_it_back() -> None:
    table_id = uuid.uuid4()
    settings = parse_settings(
        {
            "conflict": "lodge_wins",
            "properties": {
                "stage": {
                    "sources": [{"datatable_id": str(table_id), "column": "col_3"}],
                    "inverse_values": {"Scoped": "Work Scoped", "Logged": "Logged"},
                }
            },
        }
    )

    stage = settings.for_property("stage")
    assert stage.source_value("Scoped") == (True, "Work Scoped")
    assert stage.source_value("Closed") == (False, None)
    assert stage.lodge_value("Work Scoped") == "Scoped"
    assert parse_settings(settings_payload(settings)) == settings


def test_the_retired_unwritable_setting_is_accepted_and_ignored() -> None:
    settings = parse_settings({"unwritable": "flag"})

    assert settings == parse_settings({})
    assert "unwritable" not in settings_payload(settings)


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        ({"conflict": "maybe"}, "conflict must be"),
        ({"extra": 1}, "do not accept"),
        ({"properties": {"stage": {"guess": True}}}, "may only set"),
        (
            {"properties": {"stage": {"sources": [{"datatable_id": "x", "column": "c"}]}}},
            "not an id",
        ),
        ({"properties": {"stage": {"inverse_values": {"A": {"nested": 1}}}}}, "text, a number"),
    ],
)
def test_malformed_settings_are_refused_with_the_field_named(raw: dict, message: str) -> None:
    with pytest.raises(SourceWritebackSettingsError, match=message):
        parse_settings(raw)


def test_column_letters_round_trip() -> None:
    for index in (0, 25, 26, 701, 702):
        assert column_index(column_letters(index)) == index
    assert column_letters(27) == "AB"


def _payload(values: list[str]) -> dict[str, Any]:
    return {
        "sheets": [
            {
                "properties": {"title": "Pipeline", "sheetId": 9},
                "data": [{"rowData": [{"values": [{"formattedValue": v} for v in values]}]}],
            }
        ]
    }


def _record(**overrides: Any) -> dict[str, Any]:
    return {
        "spreadsheet_id": "1abc",
        "sheet": "Pipeline",
        "row": 4,
        "cells": {"C": "Scheduled"},
        "expected": {"A": "A1", "C": "Logged"},
        **overrides,
    }


def test_a_positional_update_sets_the_cell_and_reports_its_previous_value() -> None:
    sent: list[list[dict[str, Any]]] = []

    response = write_positional(
        _record(),
        read_row=lambda _sheet, _row: _payload(["A1", "Tovin", " Logged "]),
        batch=sent.append,
        entered=lambda value: {"userEnteredValue": {"stringValue": value}},
    )

    assert response["previous"] == {"C": " Logged "}
    start = sent[0][0]["updateCells"]["start"]
    assert (start["sheetId"], start["rowIndex"], start["columnIndex"]) == (9, 3, 2)


def test_a_changed_cell_refuses_the_update_with_its_current_value() -> None:
    with pytest.raises(ConnectorWriteError) as refused:
        write_positional(
            _record(),
            read_row=lambda _sheet, _row: _payload(["B7", "Other", "Logged"]),
            batch=lambda _requests: pytest.fail("nothing may be sent"),
            entered=lambda value: {"userEnteredValue": {"stringValue": value}},
        )

    assert refused.value.status_code == 409
    assert refused.value.response == {"changed": {"A": {"expected": "A1", "current": "B7"}}}


@pytest.mark.parametrize(
    "overrides",
    [{"row": 0}, {"row": True}, {"cells": {}}, {"expected": {"a1": "x"}}, {"key_value": "x"}],
)
def test_malformed_positional_updates_are_refused(overrides: dict[str, Any]) -> None:
    with pytest.raises(ConnectorWriteError):
        validate_positional(_record(**overrides))
