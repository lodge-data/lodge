"""Dated file drops, report-style CSV preambles, and row filters for http_dataset.

The motivating shape is a publisher that drops one CSV per day at a dated URL,
posts tomorrow's file some time today, puts a title block above the header,
and publishes every node when a project needs a handful.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import replace
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Iterable

import httpx
import pytest

import backend.core.connectors.sources.http_dataset.source as http_dataset_source
from backend.core.connectors.sources.http_dataset.date_window import (
    DateWindowConfigError,
    parse_date_window,
    render,
)
from backend.core.connectors.sources.http_dataset.durable_pages import PageCheckpoint
from backend.core.connectors.sources.http_dataset.records import (
    HttpDatasetDataError,
    parse_records,
)
from backend.core.connectors.sources.http_dataset.row_filter import (
    RowFilterConfigError,
    parse_row_filter,
)
from backend.core.connectors.sources.http_dataset.source import (
    HttpDatasetConfigError,
    HttpDatasetSource,
)

pytestmark = pytest.mark.unit

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "http_dataset"
DA_EXCERPT = (FIXTURES / "miso_20260922_da_exante_lmp_excerpt.csv").read_bytes()
RT_EXCERPT = (FIXTURES / "miso_20260922_rt_lmp_prelim_excerpt.csv").read_bytes()
# 2026-09-23 02:30 UTC is still 2026-09-22 in New York.
SYNC_TIME = datetime(2026, 9, 23, 2, 30, tzinfo=timezone.utc)

DATED_CONFIG: dict[str, Any] = {
    "dataset_url": "https://files.example.test/reports/{date:%Y%m%d}_prices.csv",
    "data_format": "csv",
    "csv_header_row": 4,
    "output_table_name": "Prices",
    "primary_key": ["market_date", "Node", "Type", "Value"],
    "date_window": json.dumps(
        {
            "timezone": "America/New_York",
            "start_offset_days": -1,
            "end_offset_days": 1,
            "label": "market_date",
            "missing": "skip",
        }
    ),
}


def _source(monkeypatch: pytest.MonkeyPatch, **overrides: Any) -> HttpDatasetSource:
    monkeypatch.setattr(http_dataset_source, "_public_url", lambda value: value)
    monkeypatch.setattr(http_dataset_source, "_sync_clock", lambda: SYNC_TIME)
    config = {**DATED_CONFIG, **overrides}
    return HttpDatasetSource({}, {key: value for key, value in config.items() if value is not None})


async def _drain(
    source: HttpDatasetSource,
    handler: Any,
    *,
    expected_error: type[BaseException] | None = None,
) -> list[dict[str, Any]]:
    transport = httpx.MockTransport(handler)
    real_client = httpx.AsyncClient

    def client(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        kwargs["transport"] = transport
        return real_client(*args, **kwargs)

    rows: list[dict[str, Any]] = []
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(http_dataset_source.httpx, "AsyncClient", client)
        stream = source.streams()[0]
        if expected_error is None:
            return [record.data async for record in stream.read_records("full_refresh", {})]
        with pytest.raises(expected_error):
            async for record in stream.read_records("full_refresh", {}):
                rows.append(record.data)
    return rows


def _files(published: dict[str, bytes], seen: list[str]) -> Any:
    def handler(request: httpx.Request) -> httpx.Response:
        name = request.url.path.rsplit("/", 1)[1]
        seen.append(name)
        if name in published:
            return httpx.Response(200, content=published[name])
        return httpx.Response(404, request=request)

    return handler


class TestDateWindowConfig:
    def test_window_resolves_in_its_timezone_not_utc(self) -> None:
        eastern = parse_date_window(
            {"timezone": "America/New_York", "start_offset_days": -1, "end_offset_days": 1}
        )
        utc = parse_date_window({"start_offset_days": -1, "end_offset_days": 1})
        assert eastern is not None and utc is not None
        assert eastern.dates(SYNC_TIME) == (
            date(2026, 9, 21),
            date(2026, 9, 22),
            date(2026, 9, 23),
        )
        assert utc.dates(SYNC_TIME) == (
            date(2026, 9, 22),
            date(2026, 9, 23),
            date(2026, 9, 24),
        )

    def test_placeholders_render_default_and_strftime_forms(self) -> None:
        day = date(2026, 9, 22)
        assert render("https://x.test/{date:%Y%m%d}_a.csv?d={date}", day) == (
            "https://x.test/20260922_a.csv?d=2026-09-22"
        )
        assert render({"filters": {"day": "{date:%m/%d/%Y}"}, "n": 3}, day) == {
            "filters": {"day": "09/22/2026"},
            "n": 3,
        }

    @pytest.mark.parametrize(
        ("raw", "message"),
        [
            ({"start_offset_days": 1, "end_offset_days": 0}, "must not be after"),
            ({"start_offset_days": -400, "end_offset_days": 0}, "401 dates"),
            ({"timezone": "Mars/Olympus"}, "not an IANA timezone"),
            ({"missing": "ignore"}, "missing must be one of"),
            ({"start_offset": -3}, "unknown fields: start_offset"),
            ({"start_offset_days": "-3"}, "integer number of days"),
            ("{not json", "not valid JSON"),
        ],
    )
    def test_invalid_windows_fail_at_config_time(self, raw: Any, message: str) -> None:
        with pytest.raises(DateWindowConfigError, match=message):
            parse_date_window(raw)

    def test_a_400_date_backfill_is_allowed(self) -> None:
        window = parse_date_window({"start_offset_days": -399, "end_offset_days": 0})
        assert window is not None
        assert len(window.dates(SYNC_TIME)) == 400

    def test_window_without_a_placeholder_is_rejected(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        with pytest.raises(HttpDatasetConfigError, match="placeholder"):
            _source(monkeypatch, dataset_url="https://files.example.test/latest.csv")

    def test_window_times_sweep_is_capped(self, monkeypatch: pytest.MonkeyPatch) -> None:
        with pytest.raises(HttpDatasetConfigError, match="1200 request walks"):
            _source(
                monkeypatch,
                date_window=json.dumps({"start_offset_days": -399, "end_offset_days": 0}),
                parameter_sweep=json.dumps([{"param": "zone", "values": ["a", "b", "c"]}]),
            )

    def test_window_requires_the_standard_request_profile(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        with pytest.raises(HttpDatasetConfigError, match="date_window require"):
            _source(monkeypatch, request_profile="browser_compatible")


class TestDatedSync:
    @pytest.mark.anyio
    async def test_each_window_date_is_fetched_and_labelled(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        source = _source(monkeypatch)
        seen: list[str] = []
        rows = await _drain(
            source,
            _files(
                {"20260921_prices.csv": RT_EXCERPT, "20260922_prices.csv": DA_EXCERPT},
                seen,
            ),
        )

        assert seen == ["20260921_prices.csv", "20260922_prices.csv", "20260923_prices.csv"]
        assert {row["market_date"] for row in rows} == {"2026-09-21", "2026-09-22"}
        assert len(rows) == 12
        assert source._skipped_dates == ["2026-09-23"]

    @pytest.mark.anyio
    async def test_missing_fail_turns_a_404_into_a_failed_sync(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        source = _source(
            monkeypatch,
            date_window=json.dumps({"start_offset_days": 0, "end_offset_days": 1}),
        )
        seen: list[str] = []
        await _drain(
            source,
            _files({"20260923_prices.csv": DA_EXCERPT}, seen),
            expected_error=httpx.HTTPStatusError,
        )
        assert seen == ["20260923_prices.csv", "20260924_prices.csv"]

    @pytest.mark.anyio
    async def test_skip_still_fails_on_errors_that_are_not_a_missing_file(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        source = _source(monkeypatch)

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(503, request=request)

        with pytest.raises(httpx.HTTPStatusError) as raised:
            await _drain(source, handler, expected_error=None)
        assert raised.value.response.status_code == 503

    @pytest.mark.anyio
    async def test_410_is_a_missing_file_too(self, monkeypatch: pytest.MonkeyPatch) -> None:
        source = _source(monkeypatch)

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(410, request=request)

        assert await _drain(source, handler) == []
        assert source._skipped_dates == ["2026-09-21", "2026-09-22", "2026-09-23"]

    @pytest.mark.anyio
    async def test_row_filter_keeps_only_matching_rows(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        source = _source(
            monkeypatch,
            row_filter=json.dumps({"column": "Node", "pattern": r"(ALTE|WEC)\..*"}),
        )
        rows = await _drain(source, _files({"20260922_prices.csv": DA_EXCERPT}, []))

        assert [(row["Node"], row["Value"]) for row in rows] == [
            ("ALTE.ALTE", "LMP"),
            ("ALTE.ALTE", "MCC"),
        ]

    @pytest.mark.anyio
    async def test_dated_sweep_composes_with_pagination(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Date is the outer axis; each date x zone walks its pages to the end."""
        source = _source(
            monkeypatch,
            dataset_url="https://api.example.test/prices?day={date}",
            data_format="json",
            records_path="results",
            csv_header_row=None,
            primary_key=["market_date", "zone", "id"],
            date_window=json.dumps(
                {"start_offset_days": -1, "end_offset_days": 0, "label": "market_date"}
            ),
            parameter_sweep=json.dumps([{"param": "zone", "values": ["n", "s"], "label": "zone"}]),
            pagination=json.dumps({"mode": "page_number", "param": "page", "max_pages": 5}),
        )
        seen: list[tuple[str, str, str]] = []

        def handler(request: httpx.Request) -> httpx.Response:
            params = request.url.params
            key = (params["day"], params["zone"], params["page"])
            seen.append(key)
            rows = [{"id": f"{key[1]}{key[2]}"}] if key[2] in {"1", "2"} else []
            return httpx.Response(200, json={"results": rows})

        rows = await _drain(source, handler)

        assert seen == [
            (day, zone, page)
            for day in ("2026-09-22", "2026-09-23")
            for zone in ("n", "s")
            for page in ("1", "2", "3")
        ]
        assert len(rows) == 8
        assert rows[0] == {"id": "n1", "zone": "n", "market_date": "2026-09-22"}
        assert rows[-1] == {"id": "s2", "zone": "s", "market_date": "2026-09-23"}

    @pytest.mark.anyio
    async def test_a_fully_filtered_page_does_not_end_the_walk(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        source = _source(
            monkeypatch,
            dataset_url="https://api.example.test/items",
            data_format="json",
            records_path="results",
            csv_header_row=None,
            date_window=None,
            primary_key=["id"],
            row_filter=json.dumps({"column": "kind", "values": ["keep"]}),
            pagination=json.dumps({"mode": "page_number", "param": "page", "max_pages": 5}),
        )

        def handler(request: httpx.Request) -> httpx.Response:
            page = int(request.url.params["page"])
            rows = {
                1: [{"id": "1", "kind": "drop"}],
                2: [{"id": "2", "kind": "keep"}],
            }.get(page, [])
            return httpx.Response(200, json={"results": rows})

        rows = await _drain(source, handler)
        assert rows == [{"id": "2", "kind": "keep"}]

    def test_check_connection_treats_a_missing_dated_file_as_reachable(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        source = _source(monkeypatch)
        requested: list[str] = []
        real_client = httpx.Client

        def handler(request: httpx.Request) -> httpx.Response:
            requested.append(request.url.path)
            return httpx.Response(404, request=request)

        def client(*args: Any, **kwargs: Any) -> httpx.Client:
            kwargs["transport"] = httpx.MockTransport(handler)
            return real_client(*args, **kwargs)

        monkeypatch.setattr(http_dataset_source.httpx, "Client", client)
        assert source.check_connection() == (True, None)
        # The oldest window date is the one probed.
        assert requested == ["/reports/20260921_prices.csv"]


class _MemoryRuntime:
    def __init__(self, combination_count: int) -> None:
        job_id = uuid.uuid4()
        self.stored = PageCheckpoint(
            sync_id=uuid.uuid4(),
            started_job_id=job_id,
            last_job_id=job_id,
            plan_fingerprint="plan",
            combination_count=combination_count,
        )
        self.committed_pages: list[list[dict[str, Any]]] = []

    def prepare(self, state: dict[str, Any] | None) -> PageCheckpoint:
        del state
        return self.stored

    def persisted_state(self) -> dict[str, Any]:
        return self.stored.as_state()

    def commit_page(self, rows: Iterable[dict[str, Any]], **position: Any) -> PageCheckpoint:
        page = list(rows)
        self.committed_pages.append(page)
        self.stored = replace(
            self.stored,
            rows=self.stored.rows + len(page),
            pages=self.stored.pages + (1 if page else 0),
            **position,
        )
        return self.stored


class TestDurableDatedSync:
    @pytest.mark.anyio
    async def test_skipped_dates_ride_the_durable_checkpoint(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        source = _source(monkeypatch)
        runtime = _MemoryRuntime(len(source._targets))
        source._durable_pages = runtime  # type: ignore[assignment]

        rows = await _drain(source, _files({"20260922_prices.csv": DA_EXCERPT}, []))

        assert len(rows) == 6
        assert runtime.committed_pages[0] == []
        assert len(runtime.committed_pages[1]) == 6
        assert runtime.stored.skipped == ("2026-09-21", "2026-09-23")
        assert runtime.stored.complete is True
        state = runtime.stored.as_state()["http_dataset_pages"]
        assert state["skipped"] == ["2026-09-21", "2026-09-23"]
        restored = PageCheckpoint.from_state(
            runtime.stored.as_state(), fingerprint="plan", combination_count=3
        )
        assert restored is not None and restored.skipped == runtime.stored.skipped

    @pytest.mark.anyio
    async def test_durable_walk_continues_past_a_fully_filtered_page(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        source = _source(
            monkeypatch,
            dataset_url="https://api.example.test/items/{date}",
            data_format="json",
            records_path="results",
            csv_header_row=None,
            primary_key=["id"],
            date_window=json.dumps({"start_offset_days": 0, "end_offset_days": 0}),
            row_filter=json.dumps({"column": "kind", "values": ["keep"]}),
            pagination=json.dumps({"mode": "page_number", "param": "page", "max_pages": 5}),
        )
        runtime = _MemoryRuntime(len(source._targets))
        source._durable_pages = runtime  # type: ignore[assignment]

        def handler(request: httpx.Request) -> httpx.Response:
            assert request.url.path == "/items/2026-09-23"
            page = int(request.url.params["page"])
            rows = {1: [{"id": "1", "kind": "drop"}], 2: [{"id": "2", "kind": "keep"}]}
            return httpx.Response(200, json={"results": rows.get(page, [])})

        rows = await _drain(source, handler)
        assert rows == [{"id": "2", "kind": "keep"}]
        assert runtime.stored.complete is True


class TestFingerprint:
    def test_window_offsets_and_sync_day_both_change_the_fingerprint(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        base = _source(monkeypatch)._durable_plan_fingerprint()
        widened = _source(
            monkeypatch,
            date_window=json.dumps(
                {
                    "timezone": "America/New_York",
                    "start_offset_days": -3,
                    "end_offset_days": 1,
                    "label": "market_date",
                    "missing": "skip",
                }
            ),
        )._durable_plan_fingerprint()
        monkeypatch.setattr(
            http_dataset_source,
            "_sync_clock",
            lambda: datetime(2026, 9, 24, 2, 30, tzinfo=timezone.utc),
        )
        next_day = HttpDatasetSource({}, DATED_CONFIG)._durable_plan_fingerprint()

        assert len({base, widened, next_day}) == 3
        # Same config, same sync day: a retry resumes the same checkpoint.
        assert _source(monkeypatch)._durable_plan_fingerprint() == base

    def test_absent_options_leave_the_fingerprint_payload_unchanged(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        source = _source(
            monkeypatch,
            dataset_url="https://api.example.test/items",
            date_window=None,
            csv_header_row=None,
            primary_key=["id"],
        )
        assert source._shaping_fingerprint() == {}
        assert source._multi_request is False
        filtered = _source(
            monkeypatch,
            row_filter=json.dumps({"column": "Node", "values": ["AECI"]}),
        )
        assert filtered._shaping_fingerprint()["row_filter"] == {
            "column": "Node",
            "pattern": None,
            "values": ["AECI"],
        }


class TestCsvHeaderRow:
    @pytest.mark.parametrize("payload", [DA_EXCERPT, RT_EXCERPT], ids=["lf", "crlf"])
    def test_preamble_lines_above_the_header_are_ignored(self, payload: bytes) -> None:
        rows = parse_records(
            payload + b"\r\n\r\n",
            data_format="csv",
            records_path=None,
            archive_member=None,
            required_columns=["Node", "HE 24"],
            primary_key=["Node", "Type", "Value"],
            csv_header_row=4,
        )
        assert len(rows) == 6
        assert list(rows[0])[:4] == ["Node", "Type", "Value", "HE 1"]
        assert rows[0]["Node"] == "AECI"

    def test_header_row_past_the_end_of_the_file_fails(self) -> None:
        with pytest.raises(HttpDatasetDataError, match="ends after 3 lines"):
            parse_records(
                b"a\nb\nc\n",
                data_format="csv",
                records_path=None,
                archive_member=None,
                required_columns=[],
                primary_key=["x"],
                csv_header_row=5,
            )

    def test_header_row_needs_a_csv_format(self, monkeypatch: pytest.MonkeyPatch) -> None:
        with pytest.raises(HttpDatasetConfigError, match="needs a CSV data_format"):
            _source(monkeypatch, data_format="json")


class TestRowFilter:
    def _rows(self, row_filter: dict[str, Any]) -> list[dict[str, Any]]:
        return parse_records(
            DA_EXCERPT,
            data_format="csv",
            records_path=None,
            archive_member=None,
            required_columns=[],
            primary_key=["Node"],
            csv_header_row=4,
            source_row_number_column="source_row",
            row_filter=parse_row_filter(row_filter),
        )

    def test_pattern_must_match_the_whole_value(self) -> None:
        assert self._rows({"column": "Node", "pattern": "AEC"}) == []
        kept = self._rows({"column": "Node", "pattern": "AEC.*"})
        # Source row numbers still identify each row's position in the file.
        assert [(row["Node"], row["source_row"]) for row in kept] == [
            ("AECI", "1"),
            ("AECI", "4"),
        ]

    def test_values_match_exact_strings(self) -> None:
        kept = self._rows({"column": "Value", "values": ["MCC"]})
        assert [row["Node"] for row in kept] == ["AECI", "ALTE.ALTE", "AMIL.BGS6"]

    def test_unknown_column_names_the_available_ones(self) -> None:
        with pytest.raises(HttpDatasetDataError, match=r"'node' .*available columns: Node, Type"):
            self._rows({"column": "node", "values": ["AECI"]})

    @pytest.mark.parametrize(
        ("raw", "message"),
        [
            ({"column": "Node"}, "exactly one of pattern or values"),
            ({"column": "Node", "pattern": "A", "values": ["A"]}, "exactly one"),
            ({"column": "Node", "pattern": "("}, "not a valid regex"),
            ({"column": "Node", "values": []}, "non-empty array"),
            ({"pattern": "A"}, "column is required"),
            ({"column": "Node", "values": ["A"], "mode": "x"}, "unknown fields"),
        ],
    )
    def test_invalid_filters_fail_at_config_time(self, raw: Any, message: str) -> None:
        with pytest.raises(RowFilterConfigError, match=message):
            parse_row_filter(raw)
