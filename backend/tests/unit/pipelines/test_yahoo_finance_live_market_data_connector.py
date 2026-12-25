from __future__ import annotations

from datetime import datetime, timezone

import pandas as pd
import pytest
from sqlmodel import Session, select

from backend.core.connectors.sources.tabular_sync import commit_tabular_table
from backend.core.connectors.sources.yahoo_finance_live_market_data import (
    YahooFinanceLiveMarketDataConfigError,
    YahooFinanceLiveMarketDataSource,
    _chart_payload_to_row,
    _frame_to_row,
)
from backend.models.connectors.configs import ConnectorConfig
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable

pytestmark = pytest.mark.unit


def test_decodes_yahoo_streamer_pricing_frame() -> None:
    row = _frame_to_row(
        "CgRQTFRSFWamAEMYgPei0dtnKgNOTVMwCDgCRaR3Dz5lAFA4PtgBBA==",
        received_at="2026-06-18T18:00:00+00:00",
    )

    assert row is not None
    assert row["symbol"] == "PLTR"
    assert row["price"] == pytest.approx(128.64999389648438)
    assert row["exchange"] == "NMS"
    assert row["change_percent"] == pytest.approx(0.14010483026504517)
    assert row["change"] == pytest.approx(0.17999267578125)
    assert row["event_time_ms"] == 1781825560000
    assert row["event_time"] == datetime.fromtimestamp(
        1781825560000 / 1000,
        tz=timezone.utc,
    ).isoformat()
    assert row["source"] == "yahoo_finance_live"


def test_decodes_yahoo_chart_snapshot_fallback() -> None:
    row = _chart_payload_to_row(
        "PLTR",
        {
            "chart": {
                "result": [
                    {
                        "meta": {
                            "currency": "USD",
                            "symbol": "PLTR",
                            "exchangeName": "NMS",
                            "instrumentType": "EQUITY",
                            "regularMarketTime": 1781812800,
                            "regularMarketPrice": 128.47,
                            "regularMarketDayHigh": 131.41,
                            "regularMarketDayLow": 125.01,
                            "regularMarketVolume": 50135588,
                            "shortName": "Palantir Technologies Inc.",
                            "previousClose": 130.63,
                        },
                        "timestamp": [1781812740, 1781812800],
                        "indicators": {"quote": [{"close": [128.41, 128.47]}]},
                    }
                ]
            }
        },
        received_at="2026-06-18T18:00:00+00:00",
    )

    assert row is not None
    assert row["symbol"] == "PLTR"
    assert row["price"] == pytest.approx(128.47)
    assert row["source"] == "yahoo_finance_chart"
    assert row["channel"] == "chart_snapshot"
    assert row["event_time_ms"] == 1781812800000
    assert row["event_time"] == datetime.fromtimestamp(
        1781812800,
        tz=timezone.utc,
    ).isoformat()
    assert row["change"] == pytest.approx(-2.16)
    assert row["change_percent"] == pytest.approx(-1.653525)


def test_stream_and_chart_rows_have_stable_table_schema() -> None:
    stream_row = _frame_to_row(
        "CgRQTFRSFWamAEMYgPei0dtnKgNOTVMwCDgCRaR3Dz5lAFA4PtgBBA==",
        received_at="2026-06-18T18:00:00+00:00",
    )
    chart_row = _chart_payload_to_row(
        "LLY",
        {
            "chart": {
                "result": [
                    {
                        "meta": {
                            "currency": "USD",
                            "symbol": "LLY",
                            "exchangeName": "NYQ",
                            "instrumentType": "EQUITY",
                            "regularMarketTime": 1781812800,
                            "regularMarketPrice": 892.13,
                            "regularMarketVolume": 12345,
                            "priceHint": 2,
                        },
                        "timestamp": [1781812800],
                        "indicators": {"quote": [{"close": [892.13]}]},
                    }
                ]
            }
        },
        received_at="2026-06-18T18:00:01+00:00",
    )

    assert stream_row is not None
    assert chart_row is not None
    frame = pd.DataFrame([stream_row, chart_row])

    assert frame["quote_type"].map(lambda value: value is None or isinstance(value, str)).all()
    assert frame["market_hours"].map(lambda value: value is None or isinstance(value, str)).all()
    assert frame["price_hint"].map(lambda value: value is None or isinstance(value, int)).all()


def test_requires_configured_symbols() -> None:
    with pytest.raises(YahooFinanceLiveMarketDataConfigError):
        YahooFinanceLiveMarketDataSource(credentials={}, config={})


def test_preview_output_kinds_follow_materialize_setting() -> None:
    assert YahooFinanceLiveMarketDataSource.preview_output_kinds(
        {"symbols": ["PLTR"], "materialize_tables": True}
    ) == ("tables",)
    assert YahooFinanceLiveMarketDataSource.preview_output_kinds(
        {"symbols": ["PLTR"], "materialize_tables": False}
    ) == ("documents",)


def test_live_quote_tables_do_not_collide_across_connector_configs(
    db_session: Session,
    project: Project,
    session_factory,
) -> None:
    first = ConnectorConfig(
        project_id=project.id,
        tenant_id=project.tenant_id,
        connector_type="yahoo_finance_live_market_data",
        display_name="Yahoo Finance live market data: PLTR",
        credentials_encrypted="{}",
        config_json={"symbols": ["PLTR"]},
    )
    second = ConnectorConfig(
        project_id=project.id,
        tenant_id=project.tenant_id,
        connector_type="yahoo_finance_live_market_data",
        display_name="Yahoo Finance live market data: LLY",
        credentials_encrypted="{}",
        config_json={"symbols": ["LLY"]},
    )
    db_session.add(first)
    db_session.add(second)
    db_session.commit()
    db_session.refresh(first)
    db_session.refresh(second)

    for connector, symbol in ((first, "PLTR"), (second, "LLY")):
        summary = commit_tabular_table(
            session_factory=session_factory,
            connector=connector,
            rows=[
                {
                    "event_id": f"{symbol}-1",
                    "symbol": symbol,
                    "price": 100.0,
                    "observed_at": "2026-06-18T18:00:00+00:00",
                }
            ],
            display_name="Yahoo Finance live quotes",
            source_path="yahoo_finance_live_market_data:live_quotes",
            key_columns=["event_id"],
        )
        assert summary["mode"] == "snapshot"

    tables = db_session.exec(
        select(DataTable)
        .where(DataTable.display_name == "Yahoo Finance live quotes")
        .order_by(DataTable.created_at)
    ).all()

    assert len(tables) == 2
    assert {table.connector_config_id for table in tables} == {first.id, second.id}
    assert len({table.pg_table_name for table in tables}) == 2
