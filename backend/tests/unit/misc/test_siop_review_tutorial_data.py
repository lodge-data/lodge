"""The SIOP Review walkthrough's downloads and checked numbers stay in sync with their generator."""

from __future__ import annotations

import csv
import importlib.util
import json
import sys
import zipfile
from pathlib import Path
from types import ModuleType

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).parents[4]
SCRIPT = ROOT / "scripts/exports/export-siop-tutorial-data.py"
WALKTHROUGH = ROOT / "docs/walkthroughs/siop-review.md"


@pytest.fixture(scope="module")
def exporter() -> ModuleType:
    spec = importlib.util.spec_from_file_location("export_siop_tutorial_data", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    # dataclasses resolve their module through sys.modules.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def expected(exporter: ModuleType) -> dict:
    return json.loads(exporter.EXPECTED_PATH.read_text(encoding="utf-8"))


def _row(page: str, marker: str) -> str:
    rows = [line for line in page.splitlines() if line.startswith(marker)]
    assert len(rows) == 1, f"expected one table row starting {marker!r}"
    return rows[0]


def test_committed_downloads_match_the_generator(exporter: ModuleType) -> None:
    # Loading the exporter puts scripts/ on sys.path, where the shared helpers live.
    from tutorial_exports import stale_paths

    stale = [str(path.relative_to(ROOT)) for path in stale_paths(exporter.expected_outputs())]
    assert stale == [], "Run scripts/exports/export-siop-tutorial-data.py to regenerate."


def test_archive_holds_exactly_the_four_tables_and_readme(exporter: ModuleType) -> None:
    with zipfile.ZipFile(exporter.ARCHIVE_PATH) as bundle:
        assert sorted(bundle.namelist()) == [
            "README.md",
            "items.csv",
            "monthly_shipments.csv",
            "plan_lines.csv",
            "plants.csv",
        ]
        with bundle.open("monthly_shipments.csv") as source:
            rows = list(csv.DictReader(line.decode("utf-8") for line in source))
    assert len(rows) == 12 * 12


def test_expected_answers_follow_the_published_formula(expected: dict) -> None:
    by_item = {item["item_id"]: item for item in expected["items"]}
    # The battery backup got more volatile than the 2025 setting allows for.
    assert expected["items_under_protected"] == ["NF-C310"]
    assert by_item["NF-C310"]["shortfall_units"] == 304
    assert by_item["NF-P100"]["recommended_safety_stock_units"] == 385
    assert expected["total_trapped_cash_usd"] == pytest.approx(581_428.50)
    assert len(expected["plan_lines_out_of_agreement"]) == 12


def test_walkthrough_quotes_the_generated_numbers(expected: dict) -> None:
    page = WALKTHROUGH.read_text(encoding="utf-8")
    assert f"${expected['total_trapped_cash_usd']:,.2f}" in page
    for item in expected["items"]:
        cells = _row(page, f"| `{item['item_id']}` |").strip("|").split("|")[2:]
        assert [cell.strip() for cell in cells] == [
            f"{item['current_safety_stock_units']:,}",
            f"{item['recommended_safety_stock_units']:,}",
            f"${item['trapped_cash_usd']:,.2f}",
            f"{item['shortfall_units']:,}",
            f"{item['days_of_supply']}",
        ], item["item_id"]
    for family in sorted({total["product_family"] for total in expected["family_month_totals"]}):
        cells = _row(page, f"| {family} |").strip("|").split("|")[1:]
        assert [cell.strip() for cell in cells] == [
            " / ".join(
                f"{total[name]:,}"
                for name in (
                    "sales_forecast_units",
                    "finance_budget_units",
                    "plant_build_plan_units",
                )
            )
            for total in expected["family_month_totals"]
            if total["product_family"] == family
        ], family
