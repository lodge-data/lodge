"""What a table row records about where it came from.

Synced spreadsheet rows record their sheet row and tab, and transform output
rows record the input rows they were built from. These tests pin both stored
forms and the rules that keep a wrong reference from ever being stored.
"""

from __future__ import annotations

import io
import json
import uuid
from datetime import datetime, timezone

import pandas as pd
import pytest
from openpyxl import Workbook

from backend.core.connectors.preview import compute_file_state
from backend.core.ingestion.sheet_positions import (
    TABLE_FORMAT_METADATA_KEY,
    TABLE_FORMAT_VERSION,
    SheetRows,
    sheet_position_values,
    with_sheet_positions,
    workbook_sheet_rows,
)
from backend.core.ingestion.structured_tables import parse_file_tables
from backend.core.tables.ingestion.column_schema import (
    INTERNAL_ROW_SOURCES_COLUMN,
    INTERNAL_SHEET_POSITION_COLUMN,
)
from backend.core.tables.transactions.fingerprint import snapshot_fingerprint
from backend.core.transforms.lineage.row_sources import (
    MAX_REFS_PER_ROW,
    encode_row_sources,
    python_row_sources,
    untraced_row_sources,
    with_row_sources,
)
from backend.tests.unit.ontology.preview_dedup_helpers import make_file

pytestmark = pytest.mark.unit

TABLE = uuid.UUID("00000000-0000-0000-0000-00000000000a")
SNAPSHOT = uuid.UUID("00000000-0000-0000-0000-00000000000b")


def workbook_bytes() -> bytes:
    book = Workbook()
    roster = book.active
    roster.title = "Roster"
    roster.append(["Name", "School", None, "Due"])
    roster.append(["Ann", "Iowa", None, "2025-08-15"])
    roster.append([None, None, None, None])  # a blank row inside the data
    roster.append(["Bob", "Ohio", None, "2025-09-01"])
    roster["A9"] = None  # formatting only, past the data
    roster["B9"].number_format = "0.00"
    notes = book.create_sheet("  Notes  ")
    notes.append(["Note"])
    notes.append(["first"])
    notes.append(["second"])
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


class TestSheetRows:
    def test_each_parsed_row_names_its_sheet_row(self):
        data = workbook_bytes()
        rows = workbook_sheet_rows(data)
        parsed = {table.sheet_name: table.dataframe for table in parse_file_tables(data, "b.xlsx")}

        assert rows["Roster"] == SheetRows((2, 3, 4), 1)
        assert rows["Notes"] == SheetRows((2, 3), 1)
        # The parser keeps the same rows, the blank one included, in sheet order.
        assert len(parsed["Roster"]) == 3
        assert parsed["Roster"].iloc[2, 0] == "Bob"

    def test_positions_are_stored_with_the_tab_id(self):
        data = workbook_bytes()
        table = next(t for t in parse_file_tables(data, "b.xlsx") if t.sheet_name == "Roster")

        df = with_sheet_positions(
            table.dataframe, "Roster", workbook_sheet_rows(data), {"Roster": 42}
        )

        positions = [json.loads(value) for value in df[INTERNAL_SHEET_POSITION_COLUMN]]
        assert positions[2] == {"row": 4, "col": 1, "gid": 42}

    def test_a_row_count_that_does_not_line_up_records_nothing(self):
        df = pd.DataFrame({"Name": ["Ann", "Bob"]})

        assert sheet_position_values(df, SheetRows((2, 3, 4), 1), 1, row_cap=100) is None
        assert sheet_position_values(df, None, 1, row_cap=100) is None

    def test_a_capped_table_keeps_the_positions_of_its_rows(self):
        df = pd.DataFrame({"Name": ["Ann", "Bob"]})

        values = sheet_position_values(df, SheetRows((2, 3, 4), 1), None, row_cap=2)

        assert [json.loads(value)["row"] for value in values or []] == [2, 3]

    def test_not_a_workbook_has_no_positions(self):
        assert workbook_sheet_rows(b"name,team\nAnn,red\n") == {}


class TestRowSourcesEncoding:
    def test_references_are_named_once_in_order(self):
        stored = json.loads(
            encode_row_sources(
                [(TABLE, SNAPSHOT, "r2"), (TABLE, SNAPSHOT, "r1"), (TABLE, SNAPSHOT, "r2")]
            )
        )

        assert stored == {
            "n": 2,
            "rows": [[str(TABLE), str(SNAPSHOT), "r2"], [str(TABLE), str(SNAPSHOT), "r1"]],
        }

    def test_a_large_fold_keeps_its_full_count(self):
        refs = [(TABLE, None, f"r{index}") for index in range(MAX_REFS_PER_ROW + 5)]

        stored = json.loads(encode_row_sources(refs))

        assert stored["n"] == MAX_REFS_PER_ROW + 5
        assert len(stored["rows"]) == MAX_REFS_PER_ROW

    def test_passed_through_input_provenance_is_replaced(self):
        df = pd.DataFrame(
            {
                "name": ["Ann"],
                INTERNAL_ROW_SOURCES_COLUMN: ["from the input"],
                INTERNAL_SHEET_POSITION_COLUMN: ["input sheet row"],
            }
        )

        out = with_row_sources(df, [untraced_row_sources("python")])

        assert list(out.columns) == ["name", INTERNAL_ROW_SOURCES_COLUMN]
        assert json.loads(out[INTERNAL_ROW_SOURCES_COLUMN][0]) == {"untraced": "python"}

    def test_one_value_per_row_is_required(self):
        with pytest.raises(ValueError):
            with_row_sources(pd.DataFrame({"name": ["Ann", "Bob"]}), ["x"])


class TestPythonRowSources:
    snapshots = {"records": (TABLE, SNAPSHOT)}

    def test_without_the_column_rows_are_untraced(self):
        values = python_row_sources(pd.DataFrame({"a": [1, 2]}), self.snapshots)

        assert [json.loads(value) for value in values] == [{"untraced": "python"}] * 2

    def test_sources_copied_from_an_input_are_not_the_codes_own(self):
        df = pd.DataFrame(
            {
                "a": [1, 2],
                INTERNAL_ROW_SOURCES_COLUMN: [
                    json.dumps({"n": 1, "rows": [[str(TABLE), str(SNAPSHOT), "r1"]]}),
                    json.dumps({"untraced": "sql"}),
                ],
            }
        )

        values = python_row_sources(df, self.snapshots)

        assert [json.loads(value) for value in values] == [{"untraced": "python"}] * 2

    def test_named_rows_are_bound_to_the_snapshot_read(self):
        df = pd.DataFrame(
            {
                "a": [1, 2],
                INTERNAL_ROW_SOURCES_COLUMN: [
                    [{"input": "records", "row_id": "r1"}, {"input": "records", "row_id": "r2"}],
                    json.dumps([{"input": "records", "row_id": "r3"}]),
                ],
            }
        )

        values = [json.loads(value) for value in python_row_sources(df, self.snapshots)]

        assert values[0]["rows"] == [
            [str(TABLE), str(SNAPSHOT), "r1"],
            [str(TABLE), str(SNAPSHOT), "r2"],
        ]
        assert values[1]["rows"] == [[str(TABLE), str(SNAPSHOT), "r3"]]

    @pytest.mark.parametrize(
        "bad",
        [
            [{"input": "elsewhere", "row_id": "r1"}],
            [{"input": "records"}],
            [{"input": "records", "row_id": "r" * 129}],
            "not json",
            {"input": "records", "row_id": "r1"},
        ],
    )
    def test_one_wrong_reference_untraces_the_whole_output(self, bad):
        df = pd.DataFrame(
            {
                "a": [1, 2],
                INTERNAL_ROW_SOURCES_COLUMN: [[{"input": "records", "row_id": "ok"}], bad],
            }
        )

        values = [json.loads(value) for value in python_row_sources(df, self.snapshots)]

        assert values == [{"untraced": "python_invalid"}] * 2


class TestFingerprint:
    schema = [
        {"name": "name", "type": "TEXT"},
        {"name": INTERNAL_ROW_SOURCES_COLUMN, "type": "TEXT"},
    ]

    @pytest.mark.parametrize(
        "previous",
        [
            untraced_row_sources("python"),
            encode_row_sources([]),
            encode_row_sources([(TABLE, SNAPSHOT, "different-row")]),
            encode_row_sources([(TABLE, None, "r1")]),
        ],
    )
    def test_repaired_or_changed_sources_are_new_content(self, previous):
        first = pd.DataFrame({"name": ["Ann"], INTERNAL_ROW_SOURCES_COLUMN: [previous]})
        second = first.assign(
            **{INTERNAL_ROW_SOURCES_COLUMN: [encode_row_sources([(TABLE, SNAPSHOT, "r1")])]}
        )

        assert snapshot_fingerprint(first, self.schema) != snapshot_fingerprint(second, self.schema)

    def test_the_values_themselves_still_do(self):
        first = pd.DataFrame({"name": ["Ann"], INTERNAL_ROW_SOURCES_COLUMN: ["x"]})
        second = pd.DataFrame({"name": ["Bob"], INTERNAL_ROW_SOURCES_COLUMN: ["x"]})

        assert snapshot_fingerprint(first, self.schema) != snapshot_fingerprint(second, self.schema)


class TestSpreadsheetResync:
    synced_at = datetime(2026, 4, 1, tzinfo=timezone.utc)

    def entry(self, metadata: dict) -> dict:
        return {
            "status": "complete",
            "updated_at": self.synced_at,
            "content_hash": "workbook-content",
            "asset_kind": "file",
            "extra_metadata": metadata,
        }

    def test_a_spreadsheet_synced_before_positions_is_read_again(self):
        file = make_file(modified_at=self.synced_at)

        state = compute_file_state(
            file, {file.path: self.entry({"source": "connector_spreadsheet"})}
        )

        assert state == "modified"

    def test_a_spreadsheet_with_positions_is_left_alone(self):
        file = make_file(modified_at=self.synced_at)
        metadata = {
            "source": "connector_spreadsheet",
            TABLE_FORMAT_METADATA_KEY: TABLE_FORMAT_VERSION,
            "structured_tables_synced_at": self.synced_at.isoformat(),
            "structured_tables_content_hash": "workbook-content",
            "structured_tables_source_modified_at": self.synced_at.isoformat(),
        }

        assert compute_file_state(file, {file.path: self.entry(metadata)}) == "unchanged"

    def test_other_files_are_not_reread(self):
        file = make_file(modified_at=self.synced_at)

        assert (
            compute_file_state(file, {file.path: self.entry({"source": "connector"})})
            == "unchanged"
        )
