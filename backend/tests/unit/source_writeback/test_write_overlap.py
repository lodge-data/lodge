"""A sheet edit waits on Google once, not once per check, and still checks first."""

from __future__ import annotations

import threading
from dataclasses import replace
from typing import Any

import httpx
import pytest

from backend.core.connectors.providers.google_drive import sheets_writeback
from backend.core.connectors.writers import ConnectorWriteError, WriteContext
from backend.core.connectors.writers import http as provider_http
from backend.modules.ontology.source_writeback import address_sheets
from backend.modules.ontology.source_writeback.scope import SourceWritebackRefused
from backend.tests.support.connector_writer_fakes import (  # noqa: F401
    FakeProvider,
    Reply,
    write_context,
    write_events,
    writer_api,
)
from backend.tests.unit.source_writeback.sheet_world import World, sheet_world_fixture  # noqa: F401
from backend.tests.unit.source_writeback.test_sheet_writeback import _edit, _seed

pytestmark = pytest.mark.usefixtures("native_scratch_for_small_tests")


def test_the_selection_check_runs_beside_the_row_read(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed(world)
    row_read = threading.Event()
    payload = world.sheet.payload

    def read(row: int) -> dict[str, Any]:
        row_read.set()
        return payload(row)

    def check(self: Any, context: Any, call: Any) -> None:
        # Run one after the other, the row is not read until this returns.
        if not row_read.wait(timeout=20):
            raise ConnectorWriteError("the row read waited for the selection check")

    monkeypatch.setattr(world.sheet, "payload", read)
    monkeypatch.setattr(address_sheets.SheetsAddresser, "preflight", check)
    _edit(world, stage="Contacted")

    assert world.sheet.cell(3, "stage") == "Contacted"


def test_a_file_out_of_selection_is_refused_and_its_cells_are_not_reported(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed(world)
    world.sheet.put(3, ["A1", "Tovin Hall", "Private", "fast"])

    def refuse(self: Any, context: Any, call: Any) -> None:
        raise ConnectorWriteError("no longer in this connection's selection", status_code=403)

    monkeypatch.setattr(address_sheets.SheetsAddresser, "preflight", refuse)
    with pytest.raises(SourceWritebackRefused, match="no longer in this connection") as refused:
        _edit(world, stage="Contacted")

    assert world.sheet.batches == []
    assert "Private" not in str(refused.value.detail())


def test_the_sheets_writer_settles_the_check_before_it_trusts_the_row(
    writer_api: FakeProvider,  # noqa: F811
    write_context: WriteContext,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sheets_writeback, "_token", lambda context, action: "token")
    writer_api.on(
        "GET",
        "/v4/spreadsheets/sheet-1",
        Reply(200, {"sheets": [{"properties": {"title": "Deals", "sheetId": 1}, "data": []}]}),
    )

    def refuse() -> None:
        raise ConnectorWriteError("out of selection", status_code=403)

    with pytest.raises(ConnectorWriteError, match="out of selection"):
        sheets_writeback.GoogleSheetsWriter().write(
            replace(write_context, settle=refuse),
            record_type="Row",
            operation="update",
            record={
                "spreadsheet_id": "sheet-1",
                "sheet": "Deals",
                "row": 2,
                "cells": {"C": "Won"},
                "expected": {"A": "D-1"},
            },
            request_id="r",
        )
    assert [request.method for request in writer_api.requests] == ["GET"]


def test_requests_share_connections_but_never_cookies(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[str | None] = []

    class Kept(httpx.BaseTransport):
        closed = False

        def handle_request(self, request: httpx.Request) -> httpx.Response:
            assert not self.closed
            seen.append(request.headers.get("cookie"))
            return httpx.Response(200, json={}, headers={"set-cookie": "account=first; Path=/"})

        def close(self) -> None:
            self.closed = True

    kept = provider_http._KeptTransport()
    kept._transport = Kept()  # type: ignore[assignment]
    monkeypatch.setattr(provider_http, "_kept_transport", lambda: kept)
    for token in ("first", "second"):
        provider_http.provider_request("Test", "GET", "https://example.test/x", token=token)

    assert seen == [None, None]


def test_a_deployment_behind_an_egress_proxy_keeps_using_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider_http._kept_transport.cache_clear()
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.test:3128")
    try:
        assert provider_http._kept_transport() is None
    finally:
        provider_http._kept_transport.cache_clear()
