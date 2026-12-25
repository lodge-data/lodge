"""Tests for the SEC EDGAR connector source."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
import pytest

from backend.core.connectors.sources import sec_edgar as edgar_module
from backend.core.connectors.sources.base import SyncMode
from backend.core.connectors.sources.registry import SourceRegistry
from backend.core.connectors.sources.sec_edgar import (
    SECEDGARCIKStream,
    SECEDGARConfigError,
    SECEDGARSource,
    _normalize_cik,
    _primary_doc_url,
    _row_from_filing,
    _zip_filings_block,
)

pytestmark = pytest.mark.unit


def _submissions(
    *,
    name: str = "Apple Inc.",
    tickers: list[str] | None = None,
    filings: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build a fake EDGAR submissions response with parallel-array filings."""

    filings = filings or []
    return {
        "cik": "320193",
        "name": name,
        "tickers": tickers if tickers is not None else ["AAPL"],
        "filings": {
            "recent": {
                "accessionNumber": [f["accessionNumber"] for f in filings],
                "filingDate": [f["filingDate"] for f in filings],
                "reportDate": [f.get("reportDate") for f in filings],
                "acceptanceDateTime": [f.get("acceptanceDateTime") for f in filings],
                "act": [f.get("act") for f in filings],
                "form": [f["form"] for f in filings],
                "fileNumber": [f.get("fileNumber") for f in filings],
                "filmNumber": [f.get("filmNumber") for f in filings],
                "primaryDocument": [f.get("primaryDocument") for f in filings],
                "primaryDocDescription": [f.get("primaryDocDescription") for f in filings],
                "isXBRL": [f.get("isXBRL", 0) for f in filings],
                "isInlineXBRL": [f.get("isInlineXBRL", 0) for f in filings],
                "size": [f.get("size") for f in filings],
            },
            "files": [],
        },
    }


def _filing(
    *,
    accession: str = "0000320193-26-000001",
    date: str = "2026-05-01",
    form: str = "10-Q",
    primary_doc: str = "aapl-20260501.htm",
) -> dict[str, Any]:
    return {
        "accessionNumber": accession,
        "filingDate": date,
        "reportDate": date,
        "acceptanceDateTime": f"{date}T17:00:00.000Z",
        "form": form,
        "primaryDocument": primary_doc,
        "primaryDocDescription": form,
        "isXBRL": 1,
        "isInlineXBRL": 1,
        "size": 12345,
    }


def _config(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {"ciks": ["320193"]}
    base.update(overrides)
    return base


def _async_collect(agen) -> list[Any]:
    async def runner() -> list[Any]:
        return [r async for r in agen]

    return asyncio.run(runner())


def _patch_clients(monkeypatch: pytest.MonkeyPatch, handler) -> None:
    transport_sync = httpx.MockTransport(handler)
    transport_async = httpx.MockTransport(handler)
    real_sync = httpx.Client.__init__
    real_async = httpx.AsyncClient.__init__

    def _sync_init(self: httpx.Client, *args: Any, **kwargs: Any) -> None:
        kwargs["transport"] = transport_sync
        real_sync(self, *args, **kwargs)

    def _async_init(self: httpx.AsyncClient, *args: Any, **kwargs: Any) -> None:
        kwargs["transport"] = transport_async
        real_async(self, *args, **kwargs)

    monkeypatch.setattr(httpx.Client, "__init__", _sync_init)
    monkeypatch.setattr(httpx.AsyncClient, "__init__", _async_init)


# -----------------------------------------------------------------------------
# Registry + spec
# -----------------------------------------------------------------------------


def test_sec_edgar_is_registered() -> None:
    assert SourceRegistry.get("sec_edgar") is SECEDGARSource


def test_spec_requires_ciks_and_has_no_credentials() -> None:
    spec = SECEDGARSource.spec()
    assert spec.connector_type == "sec_edgar"
    assert spec.config_schema["required"] == ["ciks"]
    assert spec.credentials_schema.get("properties") == {}


def test_preview_output_kinds_is_tables() -> None:
    assert SECEDGARSource.preview_output_kinds({}) == ("tables",)


# -----------------------------------------------------------------------------
# CIK normalization
# -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("320193", "0000320193"),
        ("0000320193", "0000320193"),
        ("CIK0000320193", "0000320193"),
        ("cik320193", "0000320193"),
        (320193, "0000320193"),
        ("0001140361", "0001140361"),
    ],
)
def test_normalize_cik(raw: Any, expected: str) -> None:
    assert _normalize_cik(raw) == expected


@pytest.mark.parametrize("bad", ["", "abc", "12345678901", 3.14, None, []])
def test_normalize_cik_rejects_invalid(bad: Any) -> None:
    with pytest.raises(SECEDGARConfigError):
        _normalize_cik(bad)


def test_construction_normalizes_and_dedupes_ciks() -> None:
    source = SECEDGARSource(
        credentials={},
        config={"ciks": ["320193", "0000320193", "CIK320193", "1652044"]},
    )
    assert source._ciks == ["0000320193", "0001652044"]


def test_rejects_too_many_ciks() -> None:
    with pytest.raises(SECEDGARConfigError, match="max"):
        SECEDGARSource(
            credentials={},
            config={"ciks": [str(i).zfill(10) for i in range(60)]},
        )


# -----------------------------------------------------------------------------
# Config validation
# -----------------------------------------------------------------------------


@pytest.mark.parametrize("bad", [None, [], "320193"])
def test_rejects_malformed_ciks(bad: Any) -> None:
    with pytest.raises(SECEDGARConfigError):
        SECEDGARSource(credentials={}, config={"ciks": bad})


def test_filing_types_normalizes_to_upper_and_dedupes() -> None:
    source = SECEDGARSource(
        credentials={},
        config=_config(filing_types=["10-k", "10-K", "8-k", "  10-Q  "]),
    )
    assert source._filing_types == ["10-K", "8-K", "10-Q"]


def test_filing_types_none_or_empty_means_all() -> None:
    s1 = SECEDGARSource(credentials={}, config=_config())
    s2 = SECEDGARSource(credentials={}, config=_config(filing_types=[]))
    assert s1._filing_types is None
    assert s2._filing_types is None


def test_rejects_non_list_filing_types() -> None:
    with pytest.raises(SECEDGARConfigError, match="filing_types"):
        SECEDGARSource(credentials={}, config=_config(filing_types="10-K"))


@pytest.mark.parametrize("bad", [0, 1001, True, "100"])
def test_rejects_out_of_range_max_filings(bad: Any) -> None:
    with pytest.raises(SECEDGARConfigError, match="max_filings_per_cik_per_sync"):
        SECEDGARSource(credentials={}, config=_config(max_filings_per_cik_per_sync=bad))


def test_repr_does_not_leak_credentials() -> None:
    source = SECEDGARSource(credentials={"secret": "never-render"}, config=_config())
    assert "never-render" not in repr(source)


# -----------------------------------------------------------------------------
# Helpers
# -----------------------------------------------------------------------------


def test_primary_doc_url_strips_zeros_and_dashes() -> None:
    url = _primary_doc_url("0000320193", "0000320193-26-000013", "aapl-q1.htm")
    assert url == ("https://www.sec.gov/Archives/edgar/data/320193/000032019326000013/aapl-q1.htm")


def test_primary_doc_url_returns_none_for_missing_doc() -> None:
    assert _primary_doc_url("0000320193", "0000320193-26-000013", None) is None


def test_zip_filings_block_aligns_parallel_arrays() -> None:
    sub = _submissions(
        filings=[_filing(accession="A-1"), _filing(accession="A-2", date="2026-04-01")]
    )
    zipped = _zip_filings_block(sub["filings"]["recent"])
    assert len(zipped) == 2
    assert zipped[0]["accessionNumber"] == "A-1"
    assert zipped[1]["filingDate"] == "2026-04-01"


def test_row_from_filing_populates_columns() -> None:
    row = _row_from_filing(
        cik="0000320193",
        company_name="Apple Inc.",
        ticker="AAPL",
        filing=_filing(accession="0000320193-26-000099", date="2026-05-01"),
        synced_at="2026-05-19T12:00:00+00:00",
    )
    assert row is not None
    assert row["cik"] == "0000320193"
    assert row["accession_number"] == "0000320193-26-000099"
    assert row["ticker"] == "AAPL"
    assert row["company_name"] == "Apple Inc."
    assert row["filing_type"] == "10-Q"
    assert row["filing_date"] == "2026-05-01"
    assert row["is_xbrl"] is True
    assert row["is_inline_xbrl"] is True
    assert "Archives/edgar/data/320193" in (row["primary_doc_url"] or "")


def test_row_from_filing_returns_none_without_accession() -> None:
    filing = _filing()
    del filing["accessionNumber"]
    row = _row_from_filing(
        cik="0000320193",
        company_name="Apple",
        ticker="AAPL",
        filing=filing,
        synced_at="2026-05-19T12:00:00+00:00",
    )
    assert row is None


# -----------------------------------------------------------------------------
# check_connection
# -----------------------------------------------------------------------------


def test_check_connection_succeeds_for_valid_cik(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=json.dumps(_submissions(filings=[_filing()])).encode())

    _patch_clients(monkeypatch, handler)
    source = SECEDGARSource(credentials={}, config=_config())
    ok, reason = source.check_connection()
    assert ok is True


def test_check_connection_reports_unknown_cik(monkeypatch: pytest.MonkeyPatch) -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(404, content=b"")

    _patch_clients(monkeypatch, handler)
    source = SECEDGARSource(credentials={}, config={"ciks": ["9999999999"]})
    ok, reason = source.check_connection()
    assert ok is False
    assert reason is not None and "not registered" in reason


def test_check_connection_reports_429(monkeypatch: pytest.MonkeyPatch) -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(429, content=b"")

    _patch_clients(monkeypatch, handler)
    source = SECEDGARSource(credentials={}, config=_config())
    ok, reason = source.check_connection()
    assert ok is False
    assert reason is not None and "rate-limited" in reason


# -----------------------------------------------------------------------------
# Stream iteration
# -----------------------------------------------------------------------------


def test_stream_yields_one_record_per_filing(monkeypatch: pytest.MonkeyPatch) -> None:
    filings = [
        _filing(accession="A-1", date="2026-05-01", form="10-Q"),
        _filing(accession="A-2", date="2026-04-15", form="8-K"),
    ]

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=json.dumps(_submissions(filings=filings)).encode())

    _patch_clients(monkeypatch, handler)
    source = SECEDGARSource(credentials={}, config=_config())
    stream = source.streams()[0]
    records = _async_collect(stream.read_records(SyncMode.INCREMENTAL, stream_state=None))
    assert [r.data["accession_number"] for r in records] == ["A-1", "A-2"]
    assert all(r.data["company_name"] == "Apple Inc." for r in records)
    assert all(r.data["ticker"] == "AAPL" for r in records)


def test_stream_filters_to_configured_filing_types(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    filings = [
        _filing(accession="A-1", date="2026-05-01", form="10-Q"),
        _filing(accession="A-2", date="2026-04-15", form="8-K"),
        _filing(accession="A-3", date="2026-04-10", form="4"),
    ]

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=json.dumps(_submissions(filings=filings)).encode())

    _patch_clients(monkeypatch, handler)
    source = SECEDGARSource(credentials={}, config=_config(filing_types=["10-Q", "10-K"]))
    records = _async_collect(
        source.streams()[0].read_records(SyncMode.INCREMENTAL, stream_state=None)
    )
    assert [r.data["accession_number"] for r in records] == ["A-1"]


def test_stream_skips_filings_at_or_before_prior_cursor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    filings = [
        _filing(accession="new", date="2026-05-19"),
        _filing(accession="boundary", date="2026-05-01"),
        _filing(accession="old", date="2026-04-15"),
    ]

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=json.dumps(_submissions(filings=filings)).encode())

    _patch_clients(monkeypatch, handler)
    source = SECEDGARSource(credentials={}, config=_config())
    stream = source.streams()[0]
    state = {"latest_filing_date": "2026-05-01"}
    records = _async_collect(stream.read_records(SyncMode.INCREMENTAL, stream_state=state))
    assert [r.data["accession_number"] for r in records] == ["new"]


def test_stream_respects_max_filings_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    filings = [
        _filing(accession=f"A-{i}", date=f"2026-05-{i:02d}", form="8-K") for i in range(1, 11)
    ]

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=json.dumps(_submissions(filings=filings)).encode())

    _patch_clients(monkeypatch, handler)
    source = SECEDGARSource(credentials={}, config=_config(max_filings_per_cik_per_sync=3))
    records = _async_collect(
        source.streams()[0].read_records(SyncMode.INCREMENTAL, stream_state=None)
    )
    assert len(records) == 3


def test_stream_fails_when_the_only_cik_is_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(404, content=b"")

    _patch_clients(monkeypatch, handler)
    source = SECEDGARSource(credentials={}, config={"ciks": ["9999999999"]})
    with pytest.raises(SECEDGARConfigError, match="9999999999"):
        _async_collect(source.streams()[0].read_records(SyncMode.INCREMENTAL, stream_state=None))


def test_get_updated_state_advances_per_cik_cursor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    filings = [_filing(accession="A-1", date="2026-05-01")]

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=json.dumps(_submissions(filings=filings)).encode())

    _patch_clients(monkeypatch, handler)
    source = SECEDGARSource(credentials={}, config=_config())
    stream = source.streams()[0]
    records = _async_collect(stream.read_records(SyncMode.INCREMENTAL, stream_state=None))
    new_state = stream.get_updated_state(None, records[-1].data)
    assert new_state == {"latest_filing_date": "2026-05-01"}


# -----------------------------------------------------------------------------
# Error classification
# -----------------------------------------------------------------------------


def _http_status_error(status: int) -> httpx.HTTPStatusError:
    request = httpx.Request("GET", f"{edgar_module._EDGAR_BASE}/submissions/CIK1.json")
    response = httpx.Response(status, request=request)
    return httpx.HTTPStatusError("boom", request=request, response=response)


def test_categorize_error_maps_config_to_config_invalid() -> None:
    error = SECEDGARSource.categorize_error(SECEDGARConfigError("x"))
    assert error.kind == "config_invalid"


def test_categorize_error_maps_404_to_config_invalid() -> None:
    assert SECEDGARSource.categorize_error(_http_status_error(404)).kind == "config_invalid"


def test_categorize_error_maps_429_with_retry_after() -> None:
    request = httpx.Request("GET", f"{edgar_module._EDGAR_BASE}/submissions/CIK1.json")
    response = httpx.Response(429, headers={"Retry-After": "10"}, request=request)
    exc = httpx.HTTPStatusError("boom", request=request, response=response)
    error = SECEDGARSource.categorize_error(exc)
    assert error.kind == "rate_limited"
    assert error.retry_after == 10


def test_categorize_error_maps_5xx_to_upstream_5xx() -> None:
    assert SECEDGARSource.categorize_error(_http_status_error(503)).kind == "upstream_5xx"


def test_categorize_error_maps_network() -> None:
    assert SECEDGARSource.categorize_error(httpx.ConnectError("dns")).kind == "network"


def test_stream_class_metadata() -> None:
    assert SECEDGARCIKStream.state_mode == "internal"
    assert SECEDGARCIKStream.emit_documents is False
    assert SECEDGARCIKStream.cursor_field == "filing_date"
