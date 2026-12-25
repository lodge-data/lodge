from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import backend.modules.ontology.timeseries.query as query_mod
from backend.core.tables.duckdb import NoLiveTransactionError, QueryResult
from backend.modules.ontology.timeseries.sql import TimeSeriesReadError


def test_timeseries_query_skips_spatial_extension(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, object] = {}

    def fake_query(session, datatable, sql, **kwargs):
        captured.update(kwargs)
        return QueryResult(rows=[{"value": 1}], columns=["value"])

    monkeypatch.setattr(query_mod, "query_datatable", fake_query)

    result = query_mod.query_timeseries_datatable(
        Mock(),
        SimpleNamespace(),
        "SELECT value FROM dt",
        params=[1],
    )

    assert result.rows == [{"value": 1}]
    assert captured == {"params": [1], "load_spatial": False}


def test_timeseries_query_maps_missing_snapshot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail(*args, **kwargs):
        raise NoLiveTransactionError("missing")

    monkeypatch.setattr(query_mod, "query_datatable", fail)

    with pytest.raises(TimeSeriesReadError) as raised:
        query_mod.query_timeseries_datatable(
            Mock(),
            SimpleNamespace(),
            "SELECT value FROM dt",
            params=[],
        )

    assert raised.value.kind == "gone"
