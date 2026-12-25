from __future__ import annotations

import json

import httpx
import pytest

from backend.core.connectors.sources.base import SyncMode
from backend.core.connectors.sources.wikidata import WikidataQueryStream, WikidataSource
from backend.tests.unit.pipelines.wikidata_connector_helpers import (
    async_collect,
    binding,
    config,
    patch_clients,
    sparql_response,
)

pytestmark = pytest.mark.unit


def test_stream_yields_one_record_per_binding(monkeypatch: pytest.MonkeyPatch) -> None:
    body = sparql_response(
        variables=["item", "itemLabel"],
        bindings=[
            {"item": binding("Q42"), "itemLabel": binding("Adams", type_="literal")},
            {"item": binding("Q43"), "itemLabel": binding("Bob", type_="literal")},
        ],
    )

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=json.dumps(body).encode())

    patch_clients(monkeypatch, handler)
    source = WikidataSource(credentials={}, config=config())
    stream = source.streams()[0]
    records = async_collect(stream.read_records(SyncMode.INCREMENTAL, stream_state=None))

    assert len(records) == 2
    assert records[0].data["item"] == "Q42"
    assert records[0].data["itemLabel"] == "Adams"
    assert "synced_at" in records[0].data


def test_stream_skips_rows_with_unbound_primary_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Rows whose chosen PK variable is unbound (OPTIONAL with no match)
    cannot be upserted; the stream must drop them rather than land
    null-keyed garbage."""

    body = sparql_response(
        variables=["item", "label"],
        bindings=[
            {"item": binding("Q1"), "label": binding("has-key", type_="literal")},
            {"label": binding("orphan", type_="literal")},
        ],
    )

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=json.dumps(body).encode())

    patch_clients(monkeypatch, handler)
    source = WikidataSource(credentials={}, config=config())
    stream = source.streams()[0]
    records = async_collect(stream.read_records(SyncMode.INCREMENTAL, stream_state=None))

    assert [r.data["item"] for r in records] == ["Q1"]


def test_stream_respects_max_results_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    body = sparql_response(
        variables=["item"],
        bindings=[{"item": binding(f"Q{i}")} for i in range(10)],
    )

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=json.dumps(body).encode())

    patch_clients(monkeypatch, handler)
    source = WikidataSource(credentials={}, config=config(max_results=3))
    stream = source.streams()[0]
    records = async_collect(stream.read_records(SyncMode.INCREMENTAL, stream_state=None))

    assert len(records) == 3


def test_stream_records_chosen_pk_var_on_source(monkeypatch: pytest.MonkeyPatch) -> None:
    body = sparql_response(
        variables=["entity", "label"],
        bindings=[{"entity": binding("Q1"), "label": binding("X", type_="literal")}],
    )

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=json.dumps(body).encode())

    patch_clients(monkeypatch, handler)
    source = WikidataSource(credentials={}, config=config())
    stream = source.streams()[0]
    async_collect(stream.read_records(SyncMode.INCREMENTAL, stream_state=None))

    assert source._chosen_pk_var == "entity"
    assert source._variables == ["entity", "label"]


def test_stream_emits_error_record_on_http_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(500, content=b"")

    patch_clients(monkeypatch, handler)
    source = WikidataSource(credentials={}, config=config())
    stream = source.streams()[0]
    records = async_collect(stream.read_records(SyncMode.INCREMENTAL, stream_state=None))

    assert len(records) == 1
    assert records[0].data == {"status": "error", "error": "WDQS returned HTTP 500"}


def test_stream_class_declares_internal_state_and_no_documents() -> None:
    assert WikidataQueryStream.state_mode == "internal"
    assert WikidataQueryStream.emit_documents is False
    assert WikidataQueryStream.cursor_field is None
