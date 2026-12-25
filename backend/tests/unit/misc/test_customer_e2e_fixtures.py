from __future__ import annotations

import csv
import json
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

TESTS_ROOT = Path(__file__).resolve().parents[2]
REPO_ROOT = Path(__file__).resolve().parents[4]
FIXTURE_ROOT = TESTS_ROOT / "fixtures" / "customer_e2e"
MANIFEST_PATH = FIXTURE_ROOT / "manifest.json"


def _manifest() -> dict[str, Any]:
    return json.loads(MANIFEST_PATH.read_text())


def _read_csv(relative_path: str) -> tuple[list[str], list[dict[str, str]]]:
    with (FIXTURE_ROOT / relative_path).open(newline="") as handle:
        reader = csv.DictReader(handle)
        return list(reader.fieldnames or []), list(reader)


def _identity(row: dict[str, str], columns: list[str]) -> tuple[str, ...]:
    return tuple((row.get(column) or "").strip() for column in columns)


def _parse_instant(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def test_customer_e2e_manifest_files_have_declared_keys_and_relationships() -> None:
    manifest = _manifest()
    assert manifest["version"] == 1

    loaded: dict[str, tuple[list[str], list[dict[str, str]]]] = {}
    for section in ("crm_tables", "market_streams"):
        for table in manifest[section]:
            fields, rows = _read_csv(table["path"])
            loaded[table["path"]] = (fields, rows)

            assert len(rows) == table["expected_rows"], table["path"]
            assert all(None not in row for row in rows), table["path"]
            assert set(table["primary_key"]).issubset(fields), table["path"]

            if not table.get("drift_fixture"):
                identities = [_identity(row, table["primary_key"]) for row in rows]
                assert all(all(part for part in identity) for identity in identities), table["path"]
                assert len(identities) == len(set(identities)), table["path"]

    for table in manifest["crm_tables"]:
        fields, rows = loaded[table["path"]]
        assert set(table["primary_key"]).issubset(fields)
        for foreign_key in table.get("foreign_keys", []):
            target_fields, target_rows = loaded[foreign_key["target_path"]]
            assert foreign_key["target_column"] in target_fields
            target_values = {
                (target_row[foreign_key["target_column"]] or "").strip()
                for target_row in target_rows
            }
            source_values = {
                (row[foreign_key["column"]] or "").strip()
                for row in rows
                if (row[foreign_key["column"]] or "").strip()
            }
            assert source_values <= target_values, table["path"]


def test_customer_e2e_drift_fixture_exercises_real_mapping_failures() -> None:
    _fields, messy_rows = _read_csv("crm/messy_crm_export.csv")
    _account_fields, account_rows = _read_csv("crm/accounts.csv")
    account_ids = {row["account_id"] for row in account_rows}

    account_counts = Counter(row["acct_id"] for row in messy_rows if row["acct_id"])
    assert account_counts["A100"] >= 2
    assert account_counts["A105"] >= 2
    assert any(not row["acct_id"] for row in messy_rows)
    assert any(row["acct_id"] and row["acct_id"] not in account_ids for row in messy_rows)
    assert any(row["stage"].isupper() for row in messy_rows)
    assert any(row["company"].islower() for row in messy_rows)

    renamed_columns = {"acct_id", "company", "arr", "region_text"}
    assert renamed_columns <= set(messy_rows[0])


def test_customer_e2e_market_streams_are_joinable_and_identity_safe() -> None:
    manifest = _manifest()
    _symbol_fields, symbol_rows = _read_csv("market/market_symbols.csv")
    symbols = {row["symbol"] for row in symbol_rows}

    stream_symbols: dict[str, set[str]] = {}
    for stream in manifest["market_streams"]:
        if stream["path"] == "market/market_symbols.csv":
            continue
        fields, rows = _read_csv(stream["path"])
        identities = [_identity(row, stream["primary_key"]) for row in rows]
        assert len(identities) == len(set(identities)), stream["path"]
        assert "timestamp" in fields
        for row in rows:
            _parse_instant(row["timestamp"])
        symbol_column = stream["symbol_column"]
        observed_symbols = {row[symbol_column] for row in rows}
        assert observed_symbols <= symbols
        stream_symbols[stream["path"]] = observed_symbols

    assert stream_symbols["market/coinbase_ticks.csv"] & stream_symbols[
        "market/coingecko_market_chart.csv"
    ] == {"BTC-USD", "ETH-USD"}
    assert stream_symbols["market/yahoo_intraday_bars.csv"] == {"AAPL", "PLTR", "NVDA"}


def test_customer_e2e_transforms_and_playbook_reference_the_fixture_pack() -> None:
    manifest = _manifest()
    account_health = (FIXTURE_ROOT / "transforms" / "account_health.sql").read_text()
    market_prices = (FIXTURE_ROOT / "transforms" / "combined_market_prices.sql").read_text()
    playbook = (REPO_ROOT / manifest["playbook_path"]).read_text()

    for table_name in (
        "accounts",
        "tickets",
        "product_usage",
        "opportunities",
        "invoices",
    ):
        assert table_name in account_health
    for table_name in (
        "coinbase_ticks",
        "coingecko_market_chart",
        "yahoo_intraday_bars",
        "market_symbols",
    ):
        assert table_name in market_prices

    fixture_paths = [
        table["path"] for section in ("crm_tables", "market_streams") for table in manifest[section]
    ]
    fixture_paths.extend(transform["path"] for transform in manifest["transforms"])
    for relative_path in fixture_paths:
        assert f"backend/tests/fixtures/customer_e2e/{relative_path}" in playbook

    for required_phrase in (
        "Run Order",
        "Managed Pipeline Graph",
        "Drift And Rerun Drill",
        "Acceptance Evidence",
    ):
        assert required_phrase in playbook
