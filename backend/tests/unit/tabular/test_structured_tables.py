"""Tests for structured-table parsing and connector grouping."""

from __future__ import annotations

import io
from datetime import datetime, timezone

import pandas as pd
import pytest

from backend.core.ingestion.structured_tables import (
    parse_file_tables,
    structured_group_summaries,
)
from backend.core.storage.base import FileInfo

pytestmark = pytest.mark.unit


def _file(
    path: str,
    name: str,
    *,
    folder_path: str | None = None,
    size: int = 10,
) -> FileInfo:
    return FileInfo(
        path=path,
        name=name,
        size=size,
        modified_at=datetime(2026, 4, 1, tzinfo=timezone.utc),
        mime_type="text/csv",
        folder_path=folder_path,
    )


def test_parse_excel_workbook_returns_one_table_per_sheet() -> None:
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        pd.DataFrame({"Participant ID": [1, 2], "Score": [3.5, 4.0]}).to_excel(
            writer,
            index=False,
            sheet_name="Participants",
        )
        pd.DataFrame({"Code": ["A", "B"], "Weight": [10, 20]}).to_excel(
            writer,
            index=False,
            sheet_name="Codes",
        )

    tables = parse_file_tables(buf.getvalue(), "Study Workbook.xlsx")

    assert [table.sheet_name for table in tables] == ["Participants", "Codes"]
    assert [table.sheet_index for table in tables] == [0, 1]
    assert [table.display_name for table in tables] == [
        "Study Workbook - Participants",
        "Study Workbook - Codes",
    ]
    assert tables[0].source_path_suffix == "sheet=Participants"
    assert list(tables[0].dataframe.columns) == ["participant_id", "score"]
    assert tables[0].table_count == 2


def test_parse_excel_bounds_source_filename() -> None:
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        pd.DataFrame({"A": [1]}).to_excel(writer, index=False, sheet_name="Sheet1")

    tables = parse_file_tables(buf.getvalue(), f"{'a' * 600}.xlsx")

    assert len(tables[0].source_filename) == 512
    assert tables[0].source_filename.endswith("...")


def test_structured_group_summaries_marks_workbooks_and_csv_bundles() -> None:
    workbook = _file("drive-xlsx", "Study.xlsx", folder_path="Studies", size=50)
    csv_a = _file("drive-csv-a", "people.csv", folder_path="Studies/Data", size=10)
    csv_b = _file("drive-csv-b", "events.csv", folder_path="Studies/Data", size=20)
    standalone_csv = _file("drive-csv-c", "single.csv", folder_path="Other", size=30)

    groups = structured_group_summaries([workbook, csv_a, csv_b, standalone_csv])

    assert workbook.structured_group == {
        "kind": "workbook",
        "key": "workbook:drive-xlsx",
        "label": "Study.xlsx",
        "folder_path": "Studies",
        "file_count": 1,
    }
    assert csv_a.structured_group["kind"] == "csv_bundle"
    assert csv_b.structured_group["key"] == csv_a.structured_group["key"]
    assert csv_a.structured_group["file_count"] == 2
    assert standalone_csv.structured_group is None
    assert groups == [
        {
            "kind": "csv_bundle",
            "key": "csv-bundle:Studies/Data",
            "label": "Studies/Data CSV bundle",
            "folder_path": "Studies/Data",
            "file_count": 2,
            "total_bytes": 30,
        },
        {
            "kind": "workbook",
            "key": "workbook:drive-xlsx",
            "label": "Study.xlsx",
            "folder_path": "Studies",
            "file_count": 1,
            "total_bytes": 50,
        },
    ]
