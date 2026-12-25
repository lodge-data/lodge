from __future__ import annotations

import pytest

import backend.core.connectors.sources.http_dataset.source as http_dataset_source
from backend.core.connectors.sources.http_dataset.records import (
    HttpDatasetDataError,
    parse_records,
)
from backend.core.connectors.sources.http_dataset.source import (
    HttpDatasetConfigError,
    HttpDatasetSource,
)


def test_csv_parser_supports_declared_windows_1252() -> None:
    rows = parse_records(
        "id,name\n1,Fresh Foods \N{EN DASH} Midwest\n".encode("windows-1252"),
        data_format="csv",
        records_path=None,
        archive_member=None,
        required_columns=["id", "name"],
        primary_key=["id"],
        text_encoding="windows-1252",
    )

    assert rows == [
        {
            "id": "1",
            "name": "Fresh Foods \N{EN DASH} Midwest",
            "__lodge_sheet_position": '{"row":2,"col":1}',
        }
    ]


def test_csv_parser_reports_selected_encoding_on_decode_failure() -> None:
    with pytest.raises(HttpDatasetDataError, match="not valid utf-8"):
        parse_records(
            "id,name\n1,Fresh Foods \N{EN DASH} Midwest\n".encode("windows-1252"),
            data_format="csv",
            records_path=None,
            archive_member=None,
            required_columns=["id", "name"],
            primary_key=["id"],
        )


def test_source_contract_exposes_bounded_text_encodings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(http_dataset_source, "_public_url", lambda value: value)

    source = HttpDatasetSource(
        {},
        {
            "dataset_url": "https://example.com/data.csv",
            "data_format": "csv",
            "text_encoding": "windows-1252",
            "output_table_name": "Data",
            "primary_key": ["id"],
        },
    )

    encoding_spec = HttpDatasetSource.spec().config_schema["properties"]["text_encoding"]
    assert source._text_encoding == "windows-1252"
    assert encoding_spec == {
        "type": "string",
        "enum": ["utf-8", "windows-1252", "latin-1"],
        "default": "utf-8",
    }


def test_source_rejects_unbounded_text_encoding(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(http_dataset_source, "_public_url", lambda value: value)

    with pytest.raises(HttpDatasetConfigError, match="text_encoding must be one of"):
        HttpDatasetSource(
            {},
            {
                "dataset_url": "https://example.com/data.csv",
                "data_format": "csv",
                "text_encoding": "utf-16",
                "output_table_name": "Data",
                "primary_key": ["id"],
            },
        )
