from __future__ import annotations

import gzip
import http.server
import io
import json
import threading
import time
import zipfile
from types import SimpleNamespace

import httpx
import pytest

import backend.core.connectors.sources.http_dataset.source as http_dataset_source
from backend.core.connectors.runtime.stream_reader_errors import SyncCancelledError
from backend.core.connectors.sources.http_dataset.records import (
    HttpDatasetDataError,
    iter_records,
    parse_records,
)
from backend.core.connectors.sources.http_dataset.source import (
    HttpDatasetConfigError,
    HttpDatasetSource,
)
from backend.core.connectors.sources.http_dataset.transport import (
    BrowserCompatibleResponse,
    BrowserCompatibleTransportError,
    fetch_browser_compatible,
)
from backend.core.connectors.sources.tabular_sync import _sync_idempotency_key
from backend.core.tables.ingestion.column_schema import INTERNAL_SHEET_POSITION_COLUMN
from backend.tests.support.decompression_bomb import (
    PEAK_BUDGET_BYTES,
    async_traced_peak,
    bomb_response,
    gzip_bomb,
    traced_peak,
)

POSITION = INTERNAL_SHEET_POSITION_COLUMN


def _at(row: int, file: str = "data.csv") -> str:
    return json.dumps({"row": row, "col": 1, "file": file}, separators=(",", ":"))


def _one_page(body: bytes) -> list[http_dataset_source.FetchedPage]:
    """Stand in for a completed download of a single page.

    Downloaded bodies are kept per page now that one config can describe many
    requests, so tests that used to assign a lone ``_snapshot`` blob seed the
    same thing as a one-element page list.
    """
    return [
        http_dataset_source.FetchedPage(
            body=body,
            content_type="text/csv",
            page_index=0,
            labels={},
            filename="data.csv",
        )
    ]


def test_csv_parser_preserves_complete_values() -> None:
    long_value = "x" * 20_000
    rows = parse_records(
        f"id,description\n1,{long_value}\n".encode(),
        data_format="csv",
        records_path=None,
        archive_member=None,
        required_columns=["id", "description"],
        primary_key=["id"],
    )
    assert rows == [{"id": "1", "description": long_value, POSITION: '{"row":2,"col":1}'}]


def test_zip_json_parser_selects_records_path() -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("nested/data.json", '{"payload":{"records":[{"id":"1"}]}}')
    assert parse_records(
        buffer.getvalue(),
        data_format="zip_json",
        records_path="payload.records",
        archive_member="nested/data.json",
        required_columns=["id"],
        primary_key=["id"],
    ) == [{"id": "1"}]


def test_records_path_indexes_into_an_array_envelope() -> None:
    """The World Bank answers [metadata, rows]; the rows live at index 1."""
    assert parse_records(
        b'[{"page":1,"total":2},[{"id":"USA","value":"1"},{"id":"CAN","value":"2"}]]',
        data_format="json",
        records_path="1",
        archive_member=None,
        required_columns=["id", "value"],
        primary_key=["id"],
    ) == [{"id": "USA", "value": "1"}, {"id": "CAN", "value": "2"}]


def test_records_path_accepts_a_negative_array_index() -> None:
    assert parse_records(
        b'[{"page":1},[{"id":"USA"}]]',
        data_format="json",
        records_path="-1",
        archive_member=None,
        required_columns=["id"],
        primary_key=["id"],
    ) == [{"id": "USA"}]


def test_records_path_mixes_object_keys_and_array_indexes() -> None:
    assert parse_records(
        b'{"results":[{"skip":true},{"rows":[{"id":"1"}]}]}',
        data_format="json",
        records_path="results.1.rows",
        archive_member=None,
        required_columns=["id"],
        primary_key=["id"],
    ) == [{"id": "1"}]


def test_records_path_missing_key_names_the_available_keys() -> None:
    with pytest.raises(HttpDatasetDataError, match=r"'rows' was not found.*keys: data, meta"):
        parse_records(
            b'{"data":[],"meta":{}}',
            data_format="json",
            records_path="rows",
            archive_member=None,
            required_columns=[],
            primary_key=["id"],
        )


def test_records_path_out_of_range_index_names_the_array_length() -> None:
    with pytest.raises(HttpDatasetDataError, match=r"'5' is out of range.*a 2-item array"):
        parse_records(
            b'[{"page":1},[{"id":"1"}]]',
            data_format="json",
            records_path="5",
            archive_member=None,
            required_columns=[],
            primary_key=["id"],
        )


def test_records_path_non_index_segment_on_an_array_explains_the_shape() -> None:
    with pytest.raises(HttpDatasetDataError, match=r"'rows' is not an array index.*0-based"):
        parse_records(
            b'[{"page":1},[{"id":"1"}]]',
            data_format="json",
            records_path="rows",
            archive_member=None,
            required_columns=[],
            primary_key=["id"],
        )


def test_records_path_into_a_scalar_names_the_walked_location() -> None:
    with pytest.raises(
        HttpDatasetDataError, match=r"'deeper' cannot be read.*after data.count is a number"
    ):
        parse_records(
            b'{"data":{"count":7}}',
            data_format="json",
            records_path="data.count.deeper",
            archive_member=None,
            required_columns=[],
            primary_key=["id"],
        )


def test_records_path_key_preview_summarises_a_very_wide_object() -> None:
    payload = json.dumps({f"k{index}": index for index in range(25)}).encode()
    with pytest.raises(HttpDatasetDataError, match=r"k19 \(\+5 more\)"):
        parse_records(
            payload,
            data_format="json",
            records_path="rows",
            archive_member=None,
            required_columns=[],
            primary_key=["id"],
        )


def test_columnar_orientation_zips_parallel_arrays_into_rows() -> None:
    """Open-Meteo answers with a column per field rather than a row per hour."""
    assert parse_records(
        b'{"hourly":{"time":["2026-09-09T00:00","2026-09-09T01:00"],"temperature_2m":[11.4,10.9]}}',
        data_format="json",
        records_path="hourly",
        archive_member=None,
        required_columns=["time", "temperature_2m"],
        primary_key=["time"],
        record_orientation="columns",
    ) == [
        {"time": "2026-09-09T00:00", "temperature_2m": 11.4},
        {"time": "2026-09-09T01:00", "temperature_2m": 10.9},
    ]


def test_columnar_orientation_repeats_scalars_on_every_row() -> None:
    assert parse_records(
        b'{"station":"KMSN","elevation":264,"time":["00:00","01:00"],"temp":[1,2]}',
        data_format="json",
        records_path=None,
        archive_member=None,
        required_columns=["station", "time"],
        primary_key=["time"],
        record_orientation="columns",
    ) == [
        {"station": "KMSN", "elevation": 264, "time": "00:00", "temp": 1},
        {"station": "KMSN", "elevation": 264, "time": "01:00", "temp": 2},
    ]


def test_columnar_orientation_rejects_unalignable_arrays() -> None:
    with pytest.raises(HttpDatasetDataError, match=r"differing lengths.*time=2, temp=1"):
        parse_records(
            b'{"time":["00:00","01:00"],"temp":[1]}',
            data_format="json",
            records_path=None,
            archive_member=None,
            required_columns=[],
            primary_key=["time"],
            record_orientation="columns",
        )


def test_columnar_length_mismatch_detail_is_bounded() -> None:
    """The message is persisted on run rows, so a wide object must not write all of it."""
    payload = {f"c{index}": [index] for index in range(25)}
    payload["ragged"] = [1, 2]
    with pytest.raises(HttpDatasetDataError, match=r"differing lengths.*\(\+6 more\)"):
        parse_records(
            json.dumps(payload).encode(),
            data_format="json",
            records_path=None,
            archive_member=None,
            required_columns=[],
            primary_key=["c0"],
            record_orientation="columns",
        )


def test_columnar_orientation_rejects_a_non_object_selection() -> None:
    with pytest.raises(HttpDatasetDataError, match=r'"columns" needs an object.*a 1-item array'):
        parse_records(
            b'[{"id":"1"}]',
            data_format="json",
            records_path=None,
            archive_member=None,
            required_columns=[],
            primary_key=["id"],
            record_orientation="columns",
        )


def test_columnar_orientation_rejects_an_object_without_arrays() -> None:
    with pytest.raises(HttpDatasetDataError, match=r'"columns" needs at least one array-valued'):
        parse_records(
            b'{"station":"KMSN","elevation":264}',
            data_format="json",
            records_path=None,
            archive_member=None,
            required_columns=[],
            primary_key=["station"],
            record_orientation="columns",
        )


def test_row_orientation_on_columnar_payload_names_the_option_that_reads_it() -> None:
    with pytest.raises(
        HttpDatasetDataError,
        match=r'parallel arrays; set record_orientation to "columns".*Columns: time, temp',
    ):
        parse_records(
            b'{"hourly":{"time":["00:00"],"temp":[1]}}',
            data_format="json",
            records_path="hourly",
            archive_member=None,
            required_columns=[],
            primary_key=["time"],
        )


def test_row_orientation_names_the_offending_entry_type() -> None:
    with pytest.raises(HttpDatasetDataError, match=r"entries include a string"):
        parse_records(
            b'[{"id":"1"},"not-a-row"]',
            data_format="json",
            records_path=None,
            archive_member=None,
            required_columns=[],
            primary_key=["id"],
        )


def test_flatten_columns_expands_a_named_attribute_bag() -> None:
    assert parse_records(
        b'[{"id":"a","properties":{"mag":3.7,"place":"26 km W of Petrolia, CA"}}]',
        data_format="json",
        records_path=None,
        archive_member=None,
        required_columns=["properties_mag", "properties_place"],
        primary_key=["id"],
        flatten_columns=["properties"],
    ) == [{"id": "a", "properties_mag": 3.7, "properties_place": "26 km W of Petrolia, CA"}]


def test_flatten_columns_keeps_unnamed_nested_values_as_readable_json() -> None:
    """A GeoJSON feature: expand properties, leave geometry whole and parseable."""
    rows = parse_records(
        b'[{"id":"a","properties":{"mag":3.7},'
        b'"geometry":{"type":"Point","coordinates":[-124.58,40.29,19.2]}}]',
        data_format="json",
        records_path=None,
        archive_member=None,
        required_columns=["properties_mag", "geometry"],
        primary_key=["id"],
        flatten_columns=["properties"],
    )
    assert rows[0]["properties_mag"] == 3.7
    # Not a dict and not a Python repr: the DataTable records this column as
    # TEXT, and every downstream geometry reader parses it as JSON.
    assert isinstance(rows[0]["geometry"], str)
    assert json.loads(rows[0]["geometry"]) == {
        "type": "Point",
        "coordinates": [-124.58, 40.29, 19.2],
    }


def test_flatten_columns_serialises_nested_values_inside_a_flattened_bag() -> None:
    rows = parse_records(
        b'[{"id":"a","properties":{"event":"Flood","geocode":{"SAME":["012"]}}}]',
        data_format="json",
        records_path=None,
        archive_member=None,
        required_columns=[],
        primary_key=["id"],
        flatten_columns=["properties"],
    )
    assert rows[0]["properties_event"] == "Flood"
    assert json.loads(rows[0]["properties_geocode"]) == {"SAME": ["012"]}


def test_flatten_columns_leaves_scalars_and_unlisted_columns_alone() -> None:
    assert parse_records(
        b'[{"id":"a","n":1,"ok":true,"nothing":null,"other":{"x":1}}]',
        data_format="json",
        records_path=None,
        archive_member=None,
        required_columns=[],
        primary_key=["id"],
        flatten_columns=["missing_column"],
    ) == [{"id": "a", "n": 1, "ok": True, "nothing": None, "other": '{"x":1}'}]


def test_flatten_columns_ignores_a_named_column_that_is_not_an_object() -> None:
    assert parse_records(
        b'[{"id":"a","properties":["x","y"]}]',
        data_format="json",
        records_path=None,
        archive_member=None,
        required_columns=[],
        primary_key=["id"],
        flatten_columns=["properties"],
    ) == [{"id": "a", "properties": '["x","y"]'}]


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param(
            b'[{"id":"a","properties_mag":1,"properties":{"mag":3.7}}]',
            id="plain-column-first",
        ),
        pytest.param(
            b'[{"id":"a","properties":{"mag":3.7},"properties_mag":1}]',
            id="flattened-bag-first",
        ),
    ],
)
def test_flatten_columns_rejects_a_collision_with_an_existing_column(
    payload: bytes,
) -> None:
    """Either key order is the same clash, and reports the surviving column."""
    with pytest.raises(
        HttpDatasetDataError,
        match=r"row 1: column 'properties_mag' is produced twice",
    ):
        parse_records(
            payload,
            data_format="json",
            records_path=None,
            archive_member=None,
            required_columns=[],
            primary_key=["id"],
            flatten_columns=["properties"],
        )


def test_flatten_columns_rejects_a_value_json_cannot_represent() -> None:
    """json.loads accepts NaN and json.dumps would re-emit it, which is not JSON."""
    with pytest.raises(
        HttpDatasetDataError,
        match=r"row 1: column 'geometry' holds a value JSON cannot represent",
    ):
        parse_records(
            b'[{"id":"a","geometry":{"type":"Point","coordinates":[NaN,40.0]}}]',
            data_format="json",
            records_path=None,
            archive_member=None,
            required_columns=[],
            primary_key=["id"],
            flatten_columns=["properties"],
        )


def test_flatten_columns_applies_to_jsonl_rows() -> None:
    assert parse_records(
        b'{"id":"a","current":{"temperature_2m":11.4}}\n',
        data_format="jsonl",
        records_path=None,
        archive_member=None,
        required_columns=["current_temperature_2m"],
        primary_key=["id"],
        flatten_columns=["current"],
    ) == [{"id": "a", "current_temperature_2m": 11.4}]


def test_gzip_csv_parser_preserves_complete_values() -> None:
    long_value = "complete evidence " * 2_000
    compressed = gzip.compress(f"id,description\n1,{long_value}\n".encode())

    rows = parse_records(
        compressed,
        data_format="gzip_csv",
        records_path=None,
        archive_member=None,
        required_columns=["id", "description"],
        primary_key=["id"],
    )

    assert rows == [{"id": "1", "description": long_value, POSITION: '{"row":2,"col":1}'}]


def test_gzip_parser_rejects_invalid_archive() -> None:
    with pytest.raises(HttpDatasetDataError, match="could not decompress GZIP dataset"):
        parse_records(
            b"not-gzip",
            data_format="gzip_csv",
            records_path=None,
            archive_member=None,
            required_columns=["id"],
            primary_key=["id"],
        )


def test_compressed_parser_bounds_uncompressed_content() -> None:
    compressed = gzip.compress(b"id,description\n1,expanded content\n")

    with pytest.raises(HttpDatasetDataError, match="exceeds configured"):
        parse_records(
            compressed,
            data_format="gzip_csv",
            records_path=None,
            archive_member=None,
            required_columns=["id"],
            primary_key=["id"],
            max_uncompressed_bytes=10,
        )


def test_zip_parser_bounds_uncompressed_content() -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("data.csv", "id,description\n1,expanded content\n")

    with pytest.raises(HttpDatasetDataError, match="exceeds configured"):
        parse_records(
            buffer.getvalue(),
            data_format="zip_csv",
            records_path=None,
            archive_member="data.csv",
            required_columns=["id"],
            primary_key=["id"],
            max_uncompressed_bytes=10,
        )


def test_source_contract_exposes_gzip_formats(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(http_dataset_source, "_public_url", lambda value: value)

    source = HttpDatasetSource(
        {},
        {
            "dataset_url": "https://example.com/data.csv.gz",
            "data_format": "gzip_csv",
            "output_table_name": "Data",
            "primary_key": ["id"],
        },
    )
    formats = HttpDatasetSource.spec().config_schema["properties"]["data_format"]["enum"]

    assert source._format == "gzip_csv"
    assert formats == [
        "csv",
        "json",
        "jsonl",
        "html_table",
        "zip_csv",
        "zip_json",
        "zip_jsonl",
        "gzip_csv",
        "gzip_json",
        "gzip_jsonl",
    ]


def test_html_table_parser_expands_headers_and_preserves_complete_cells() -> None:
    long_value = "complete evidence " * 2_000
    rows = parse_records(
        f"""
        <html><table><tr><td>layout</td></tr></table>
        <table>
          <tr><th rowspan="2">Facility<br>Name/City</th><th colspan="2">Rating</th></tr>
          <tr><th>Plant</th><th>Enforce</th></tr>
          <tr><td>Acme Dairy<br>Madison</td><td>90</td><td>{long_value}</td></tr>
        </table></html>
        """.encode(),
        data_format="html_table",
        records_path=None,
        archive_member=None,
        required_columns=["Facility\nName/City", "Rating / Plant", "Rating / Enforce"],
        primary_key=["Facility\nName/City"],
        html_table_index=1,
    )

    assert rows == [
        {
            "Facility\nName/City": "Acme Dairy\nMadison",
            "Rating / Plant": "90",
            "Rating / Enforce": long_value.strip(),
        }
    ]


def test_html_table_parser_rejects_out_of_range_table() -> None:
    with pytest.raises(HttpDatasetDataError, match="out of range for 1 tables"):
        parse_records(
            b"<table><tr><th>id</th></tr><tr><td>1</td></tr></table>",
            data_format="html_table",
            records_path=None,
            archive_member=None,
            required_columns=["id"],
            primary_key=["id"],
            html_table_index=1,
        )


def test_required_column_drift_fails() -> None:
    with pytest.raises(HttpDatasetDataError, match="missing required columns: name"):
        parse_records(
            b"id\n1\n",
            data_format="csv",
            records_path=None,
            archive_member=None,
            required_columns=["id", "name"],
            primary_key=["id"],
        )


def test_empty_primary_key_value_fails() -> None:
    with pytest.raises(HttpDatasetDataError, match="row 1 has empty primary key columns: id"):
        parse_records(
            b"id,name\n,Ada\n",
            data_format="csv",
            records_path=None,
            archive_member=None,
            required_columns=["id", "name"],
            primary_key=["id"],
        )


def test_record_iterator_validates_lazily() -> None:
    rows = iter_records(
        b"id,name\n1,Ada\n,Grace\n",
        data_format="csv",
        records_path=None,
        archive_member=None,
        required_columns=["id", "name"],
        primary_key=["id"],
    )

    assert next(rows) == {"id": "1", "name": "Ada", POSITION: '{"row":2,"col":1}'}
    with pytest.raises(HttpDatasetDataError, match="row 2 has empty primary key columns: id"):
        next(rows)


def test_source_row_number_preserves_duplicate_rows_as_distinct_records() -> None:
    rows = parse_records(
        b"name,state\nAcme,WI\nAcme,WI\n",
        data_format="csv",
        records_path=None,
        archive_member=None,
        required_columns=["name", "state"],
        primary_key=["source_row_number"],
        source_row_number_column="source_row_number",
    )

    assert rows == [
        {"name": "Acme", "state": "WI", POSITION: '{"row":2,"col":1}', "source_row_number": "1"},
        {"name": "Acme", "state": "WI", POSITION: '{"row":3,"col":1}', "source_row_number": "2"},
    ]


def test_source_row_number_rejects_source_column_collision() -> None:
    with pytest.raises(HttpDatasetDataError, match="collides with a source column"):
        parse_records(
            b"source_row_number,name\nexternal,Acme\n",
            data_format="csv",
            records_path=None,
            archive_member=None,
            required_columns=["name"],
            primary_key=["source_row_number"],
            source_row_number_column="source_row_number",
        )


def test_source_snapshot_yields_bounded_batches(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(http_dataset_source, "_public_url", lambda value: value)
    source = HttpDatasetSource(
        {},
        {
            "dataset_url": "https://example.com/data.csv",
            "data_format": "csv",
            "output_table_name": "Data",
            "primary_key": ["id"],
        },
    )
    source._pages = _one_page(b"id\n1\n2\n3\n")

    assert list(source._row_batches(batch_size=2)) == [
        [{"id": "1", POSITION: _at(2)}, {"id": "2", POSITION: _at(3)}],
        [{"id": "3", POSITION: _at(4)}],
    ]


def test_source_uses_configured_materialization_batch_size(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(http_dataset_source, "_public_url", lambda value: value)
    source = HttpDatasetSource(
        {},
        {
            "dataset_url": "https://example.com/data.csv",
            "data_format": "csv",
            "output_table_name": "Data",
            "primary_key": ["id"],
            "materialization_batch_rows": 1_000,
        },
    )
    source._pages = _one_page(("id\n" + "\n".join(str(i) for i in range(1_002)) + "\n").encode())

    assert [len(batch) for batch in source._row_batches()] == [1_000, 2]


def test_record_orientation_is_validated(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(http_dataset_source, "_public_url", lambda value: value)
    with pytest.raises(HttpDatasetConfigError, match="record_orientation must be one of"):
        HttpDatasetSource(
            {},
            {
                "dataset_url": "https://example.com/data.json",
                "data_format": "json",
                "output_table_name": "Data",
                "primary_key": ["id"],
                "record_orientation": "sideways",
            },
        )


@pytest.mark.parametrize("data_format", ["csv", "jsonl", "html_table"])
def test_columnar_orientation_requires_a_json_format(
    data_format: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """CSV and JSONL are already row-shaped, so asking to unzip columns is a config bug."""
    monkeypatch.setattr(http_dataset_source, "_public_url", lambda value: value)
    with pytest.raises(HttpDatasetConfigError, match="requires a JSON data_format"):
        HttpDatasetSource(
            {},
            {
                "dataset_url": "https://example.com/data",
                "data_format": data_format,
                "output_table_name": "Data",
                "primary_key": ["id"],
                "record_orientation": "columns",
            },
        )


@pytest.mark.parametrize(
    ("data_format", "extra"),
    [
        ("json", {}),
        ("zip_json", {"archive_member": "data.json"}),
        ("gzip_json", {}),
    ],
)
def test_columnar_orientation_is_accepted_for_compressed_json(
    data_format: str, extra: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(http_dataset_source, "_public_url", lambda value: value)
    source = HttpDatasetSource(
        {},
        {
            "dataset_url": "https://example.com/data.json",
            "data_format": data_format,
            "output_table_name": "Data",
            "primary_key": ["id"],
            "record_orientation": "columns",
            **extra,
        },
    )
    assert source._record_orientation == "columns"


def test_record_orientation_changes_the_durable_plan_fingerprint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A replayed plan must not reuse pages parsed under the other orientation."""
    monkeypatch.setattr(http_dataset_source, "_public_url", lambda value: value)

    def _source(orientation: str) -> HttpDatasetSource:
        return HttpDatasetSource(
            {},
            {
                "dataset_url": "https://example.com/data.json",
                "data_format": "json",
                "output_table_name": "Data",
                "primary_key": ["id"],
                "record_orientation": orientation,
            },
        )

    assert (
        _source("rows")._durable_plan_fingerprint()
        != _source("columns")._durable_plan_fingerprint()
    )


@pytest.mark.parametrize("data_format", ["csv", "html_table", "zip_csv"])
def test_flatten_columns_requires_a_format_with_nested_values(
    data_format: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """CSV and HTML cells are already scalar, so naming one is a config mistake."""
    monkeypatch.setattr(http_dataset_source, "_public_url", lambda value: value)
    with pytest.raises(HttpDatasetConfigError, match="flatten_columns needs a JSON"):
        HttpDatasetSource(
            {},
            {
                "dataset_url": "https://example.com/data",
                "data_format": data_format,
                "output_table_name": "Data",
                "primary_key": ["id"],
                "flatten_columns": ["properties"],
                **({"archive_member": "d.csv"} if data_format == "zip_csv" else {}),
            },
        )


def test_flatten_columns_rejects_a_repeated_column(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(http_dataset_source, "_public_url", lambda value: value)
    with pytest.raises(HttpDatasetConfigError, match="names the same column twice: properties"):
        HttpDatasetSource(
            {},
            {
                "dataset_url": "https://example.com/data.json",
                "data_format": "json",
                "output_table_name": "Data",
                "primary_key": ["id"],
                "flatten_columns": ["properties", "properties"],
            },
        )


def test_flatten_columns_changes_the_durable_plan_fingerprint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A replayed plan must not reuse pages parsed with a different row shape."""
    monkeypatch.setattr(http_dataset_source, "_public_url", lambda value: value)

    def _source(flatten: list[str]) -> HttpDatasetSource:
        return HttpDatasetSource(
            {},
            {
                "dataset_url": "https://example.com/data.json",
                "data_format": "json",
                "output_table_name": "Data",
                "primary_key": ["id"],
                "flatten_columns": flatten,
            },
        )

    assert (
        _source([])._durable_plan_fingerprint()
        != _source(["properties"])._durable_plan_fingerprint()
    )


def test_materialization_batch_size_is_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(http_dataset_source, "_public_url", lambda value: value)
    with pytest.raises(HttpDatasetConfigError, match="materialization_batch_rows"):
        HttpDatasetSource(
            {},
            {
                "dataset_url": "https://example.com/data.csv",
                "data_format": "csv",
                "output_table_name": "Data",
                "primary_key": ["id"],
                "materialization_batch_rows": 100_001,
            },
        )


def test_source_snapshot_checks_cancellation_between_batches(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(http_dataset_source, "_public_url", lambda value: value)
    source = HttpDatasetSource(
        {},
        {
            "dataset_url": "https://example.com/data.csv",
            "data_format": "csv",
            "output_table_name": "Data",
            "primary_key": ["id"],
        },
    )
    source._pages = _one_page(b"id\n1\n2\n3\n")
    source._processed_rows = 3
    source._should_cancel = lambda: True

    with pytest.raises(SyncCancelledError) as raised:
        next(source._row_batches(batch_size=2))
    assert raised.value.processed_so_far == 3


def test_sync_idempotency_key_is_bounded_stable_and_scope_sensitive() -> None:
    parts = ("connector" * 20, "table" * 20, "scope" * 20, "append", "batch" * 20)

    key = _sync_idempotency_key(*parts)

    assert len(key) <= 128
    assert key == _sync_idempotency_key(*parts)
    assert key != _sync_idempotency_key(*parts[:-1], "another-batch")


def test_finalize_upserts_every_batch_without_replacing_existing_rows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(http_dataset_source, "_public_url", lambda value: value)
    source = HttpDatasetSource(
        {},
        {
            "dataset_url": "https://example.com/data.csv",
            "data_format": "csv",
            "output_table_name": "Data",
            "primary_key": ["id"],
        },
    )
    source._pages = []
    monkeypatch.setattr(
        source,
        "_row_batches",
        lambda: iter([[{"id": "1"}], [{"id": "2"}]]),
    )
    calls: list[dict[str, object]] = []

    def commit(**kwargs: object) -> dict[str, object]:
        calls.append(kwargs)
        return {
            "id": "00000000-0000-0000-0000-000000000001",
            "rows": len(kwargs["rows"]),  # type: ignore[arg-type]
            "mode": kwargs["write_mode"],
            "display_name": kwargs["display_name"],
        }

    monkeypatch.setattr(http_dataset_source, "commit_tabular_table", commit)
    result = source.finalize_sync(
        session_factory=lambda: None,  # unused because no snapshot file is stored
        connector=SimpleNamespace(
            id="connector-id",
            project_id="project-id",
            tenant_id="tenant-id",
        ),
        processed_document_ids=[],
    )

    assert [call["write_mode"] for call in calls] == ["upsert", "upsert"]
    assert calls[0]["idempotency_scope"] == calls[1]["idempotency_scope"]
    assert calls[0]["idempotency_scope"]
    assert result["http_dataset"]["rows"] == 2


def test_private_network_target_is_rejected() -> None:
    with pytest.raises(HttpDatasetConfigError, match="public fetch target"):
        HttpDatasetSource(
            {},
            {
                "dataset_url": "http://127.0.0.1/data.csv",
                "data_format": "csv",
                "output_table_name": "Data",
                "primary_key": ["id"],
            },
        )


def test_invalid_request_profile_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(http_dataset_source, "_public_url", lambda value: value)
    with pytest.raises(HttpDatasetConfigError, match="request_profile must be one of"):
        HttpDatasetSource(
            {},
            {
                "dataset_url": "https://example.com/data.csv",
                "data_format": "csv",
                "output_table_name": "Data",
                "primary_key": ["id"],
                "request_profile": "stealth",
            },
        )


@pytest.mark.asyncio
async def test_browser_compatible_profile_reads_records(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(http_dataset_source, "_public_url", lambda value: value)
    calls: list[dict[str, object]] = []

    def fake_fetch(url: str, **kwargs: object) -> BrowserCompatibleResponse:
        calls.append({"url": url, **kwargs})
        return BrowserCompatibleResponse(body=b"id,name\n1,Ada\n", content_type="text/csv")

    monkeypatch.setattr(http_dataset_source, "fetch_browser_compatible", fake_fetch)
    source = HttpDatasetSource(
        {},
        {
            "dataset_url": "https://example.com/data.csv",
            "data_format": "csv",
            "output_table_name": "Data",
            "primary_key": ["id"],
            "request_profile": "browser_compatible",
        },
    )

    records = [record async for record in source.streams()[0].read_records("full_refresh")]

    assert [record.data for record in records] == [
        {"id": "1", "name": "Ada", POSITION: '{"row":2,"col":1,"file":"data.csv"}'}
    ]
    assert [page.body for page in source._pages] == [b"id,name\n1,Ada\n"]
    assert calls[0]["url"] == "https://example.com/data.csv"
    assert calls[0]["max_download_bytes"] == 100_000_000


def test_manifest_predicts_configured_table() -> None:
    assert HttpDatasetSource.predict_table_names({"output_table_name": "Facilities"}) == [
        "Facilities"
    ]


def _auth_dataset_source(monkeypatch: pytest.MonkeyPatch) -> HttpDatasetSource:
    # egress.py resolves dataset_url and rejects unresolvable hosts; this test
    # is about error classification, not the SSRF guard.
    monkeypatch.setattr(http_dataset_source, "_public_url", lambda value: value)
    return HttpDatasetSource(
        {"api_key": "sentinel-string-should-not-appear-in-repr"},
        {
            "dataset_url": "https://example.test/ratings.csv",
            "data_format": "csv",
            "output_table_name": "Ratings",
            "primary_key": ["team"],
            "auth_type": "api_key_header",
            "auth_header_name": "X-API-Key",
        },
    )


def _status_error(status: int) -> httpx.HTTPStatusError:
    request = httpx.Request("GET", "https://example.test/ratings.csv")
    return httpx.HTTPStatusError(
        f"Client error '{status}' for url 'https://example.test/ratings.csv'",
        request=request,
        response=httpx.Response(status, request=request),
    )


@pytest.mark.parametrize(
    ("status", "expected_kind"),
    [
        (401, "auth_revoked"),
        (403, "permission_drift"),
        (404, "config_invalid"),
    ],
)
def test_auth_failures_are_terminal_not_retried(
    status: int, expected_kind: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A credential the server rejected is not a transient condition.

    These previously fell through to UNKNOWN, which is non-terminal, so an
    authenticated dataset with bad credentials spent its whole retry budget
    (5 attempts, backoff to 300s) before failing with an unhelpful kind.
    """
    error = _auth_dataset_source(monkeypatch).categorize_error(_status_error(status))

    assert error.kind == expected_kind
    assert error.is_terminal is True


@pytest.mark.parametrize("status", [429, 500, 503])
def test_rate_limits_and_upstream_faults_stay_retryable(
    status: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    error = _auth_dataset_source(monkeypatch).categorize_error(_status_error(status))

    assert error.is_terminal is False


def _positions(rows: list[dict]) -> list[dict]:
    return [json.loads(row[POSITION]) for row in rows]


def test_csv_rows_name_their_spreadsheet_row_below_a_preamble() -> None:
    """Two notes lines sit above the header, so the header is row 3 and the
    first record row 4; a quoted cell spanning two lines is still one row."""
    rows = parse_records(
        b'Report\nGenerated today\nid,note\n1,"two\nlines"\n2,plain\n',
        data_format="csv",
        records_path=None,
        archive_member=None,
        required_columns=["id"],
        primary_key=["id"],
        csv_header_row=2,
    )

    assert _positions(rows) == [{"row": 4, "col": 1}, {"row": 5, "col": 1}]
    assert rows[0]["note"] == "two\nlines"


def test_zip_csv_rows_name_the_archive_member() -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("reports/On_Time_2026_8.csv", "id\n7\n8\n")

    rows = list(
        iter_records(
            buffer.getvalue(),
            data_format="zip_csv",
            records_path=None,
            archive_member="reports/On_Time_2026_8.csv",
            required_columns=["id"],
            primary_key=["id"],
            file_name="On_Time_2026_8.zip",
        )
    )

    assert _positions(rows) == [
        {"row": 2, "col": 1, "file": "On_Time_2026_8.csv"},
        {"row": 3, "col": 1, "file": "On_Time_2026_8.csv"},
    ]


def test_filtered_csv_rows_keep_their_place_in_the_file() -> None:
    from backend.core.connectors.sources.http_dataset.row_filter import parse_row_filter

    rows = parse_records(
        b"day,id\n2026-08-20,1\n2026-08-21,2\n2026-08-20,3\n2026-08-22,4\n",
        data_format="csv",
        records_path=None,
        archive_member=None,
        required_columns=["id"],
        primary_key=["id"],
        row_filter=parse_row_filter({"column": "day", "values": ["2026-08-21", "2026-08-22"]}),
    )

    assert [row["id"] for row in rows] == ["2", "4"]
    assert _positions(rows) == [{"row": 3, "col": 1}, {"row": 5, "col": 1}]


def test_json_rows_carry_no_spreadsheet_row() -> None:
    rows = parse_records(
        b'[{"id": "1"}]',
        data_format="json",
        records_path=None,
        archive_member=None,
        required_columns=["id"],
        primary_key=["id"],
    )

    assert rows == [{"id": "1"}]


def test_a_source_column_with_lodges_position_name_is_refused() -> None:
    with pytest.raises(HttpDatasetDataError, match="which Lodge reserves"):
        parse_records(
            b"id,__lodge_sheet_position\n1,x\n",
            data_format="csv",
            records_path=None,
            archive_member=None,
            required_columns=["id"],
            primary_key=["id"],
        )


def _bomb_dataset_stream(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(http_dataset_source, "_public_url", lambda value: value)
    source = HttpDatasetSource(
        {},
        {
            "dataset_url": "https://example.com/data.json",
            "data_format": "json",
            "output_table_name": "Data",
            "primary_key": ["id"],
        },
    )
    return source.streams()[0]


async def test_dataset_download_refuses_a_gzip_bomb_without_decoding_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stream = _bomb_dataset_stream(monkeypatch)
    accept_encodings: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        accept_encodings.append(request.headers.get("accept-encoding"))
        return bomb_response(request, asynchronous=True)

    budget = 1024 * 1024
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        outcome, peak = await async_traced_peak(
            lambda: stream._download_one(
                client,
                SimpleNamespace(query_params=None, body=None),
                byte_budget=budget,
            )
        )

    assert isinstance(outcome, HttpDatasetDataError)
    assert f"this request had {budget} bytes available" in str(outcome)
    assert peak < PEAK_BUDGET_BYTES
    assert accept_encodings == ["gzip, deflate"]


async def test_dataset_refusal_body_reads_a_gzip_bomb_only_up_to_its_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stream = _bomb_dataset_stream(monkeypatch)

    def handler(request: httpx.Request) -> httpx.Response:
        return bomb_response(request, asynchronous=True, status_code=503)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        outcome, peak = await async_traced_peak(
            lambda: stream._download_one(
                client,
                SimpleNamespace(query_params=None, body=None),
                byte_budget=1024 * 1024,
            )
        )

    assert isinstance(outcome, httpx.HTTPStatusError)
    assert "(first 2,048 bytes)" in str(outcome)
    assert peak < PEAK_BUDGET_BYTES


class _BombHandler(http.server.BaseHTTPRequestHandler):
    accept_encodings: list[str | None] = []

    def do_GET(self) -> None:  # noqa: N802 - http.server's handler name
        type(self).accept_encodings.append(self.headers.get("accept-encoding"))
        bomb = gzip_bomb()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-encoding", "gzip")
        self.send_header("content-length", str(len(bomb)))
        self.end_headers()
        self.wfile.write(bomb)

    def log_message(self, *args: object) -> None:
        del args


def test_browser_compatible_fetch_refuses_a_gzip_bomb_without_decoding_it() -> None:
    _BombHandler.accept_encodings = []
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _BombHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    cap = 1024 * 1024

    def slow_cancel_check() -> bool:
        # A cancel check that waits on I/O, like the sync job's, releases the
        # GIL. libcurl keeps writing into curl_cffi's unbounded stream queue
        # meanwhile, so whatever it decodes in that window stays in memory.
        time.sleep(0.2)
        return False

    try:
        outcome, peak = traced_peak(
            lambda: fetch_browser_compatible(
                f"http://127.0.0.1:{server.server_port}/data.json",
                timeout=30,
                max_download_bytes=cap,
                validate_url=lambda value: value,
                should_cancel=slow_cancel_check,
            )
        )
    finally:
        server.shutdown()
        server.server_close()

    assert isinstance(outcome, BrowserCompatibleTransportError)
    assert f"download exceeds max_download_bytes ({cap})" in str(outcome)
    assert peak < PEAK_BUDGET_BYTES
    assert _BombHandler.accept_encodings == ["gzip, deflate"]
