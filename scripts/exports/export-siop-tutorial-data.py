#!/usr/bin/env python3
"""Export the public SIOP Review tutorial dataset and its expected answers.

The dataset is fictional evaluation data for a mid-market pump and valve
manufacturer. Every value is generated deterministically from the item
definitions below, so the CSVs, the downloadable archive, and the numbers the
tutorial tells readers to check always agree. ``--check`` fails when the
committed files differ, and the unit test runs the same comparison.
"""

from __future__ import annotations

import json
import math
import random
import statistics
import sys
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from tutorial_exports import deterministic_zip, run_export_cli, table_csv  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
OUTPUT_DIRECTORY = ROOT / "docs-site/static/downloads/siop-review-tutorial"
ARCHIVE_PATH = ROOT / "docs-site/static/downloads/lodge-siop-review-tutorial.zip"
EXPECTED_PATH = ROOT / "backend/tests/fixtures/siop_review_tutorial_expected.json"
FIXED_ZIP_TIMESTAMP = (2026, 12, 9, 0, 0, 0)
RANDOM_SEED = 20261209

HISTORY_MONTHS = [
    f"{year}-{month:02d}" for year, month in [(2025, 12)] + [(2026, m) for m in range(1, 12)]
]
PLAN_MONTHS = ["2027-01", "2027-02", "2027-03"]
INVENTORY_AS_OF = "2026-11-30"
SAFETY_STOCK_SET_ON = "2025-06-16"
SERVICE_LEVEL_Z = {"0.95": 1.645, "0.98": 2.054}
WEEKS_PER_MONTH = 52 / 12
PLAN_AGREEMENT_TOLERANCE = 0.10
PLAN_COLUMNS = ("sales_forecast_units", "finance_budget_units", "plant_build_plan_units")

PLANTS = [
    {
        "plant_id": "PLT-RAC",
        "plant_name": "Racine Assembly",
        "city": "Racine",
        "state": "WI",
        "plant_manager": "Dana Kowalski",
        "master_scheduler": "Luis Ortega",
        "monthly_capacity_hours": 9600,
    },
    {
        "plant_id": "PLT-JOL",
        "plant_name": "Joliet Machining",
        "city": "Joliet",
        "state": "IL",
        "plant_manager": "Renee Whitfield",
        "master_scheduler": "Sam Patel",
        "monthly_capacity_hours": 7200,
    },
]


@dataclass(frozen=True)
class ItemDefinition:
    item_id: str
    description: str
    product_family: str
    plant_id: str
    unit_cost_usd: float
    lead_time_weeks: int
    service_level_target: str
    abc_class: str
    mean_monthly_units: int
    demand_cv: float
    safety_stock_units: int
    on_hand_units: int
    planner: str
    sales_bias: float
    budget_bias: float
    plant_bias: float


# safety_stock_units is what the ERP holds today: set on SAFETY_STOCK_SET_ON
# during the 2025 supply scare and never revisited. The demand spread
# (demand_cv) is today's volatility, which is lower for most items and higher
# for the battery backup after the storm season.
# fmt: off
ITEMS = [
    ItemDefinition("NF-P100", "Sump pump, 1/3 HP",
        "Pumps", "PLT-RAC", 68.00, 4, "0.95", "A", 2400,
        0.12, 1900, 3100, "Alicia Moreno", 0.04, 0.12, -0.02),
    ItemDefinition("NF-P150", "Sump pump, 1/2 HP",
        "Pumps", "PLT-RAC", 84.00, 4, "0.95", "A", 1800,
        0.14, 1500, 2350, "Alicia Moreno", 0.03, 0.10, 0.00),
    ItemDefinition("NF-P300", "Utility transfer pump",
        "Pumps", "PLT-RAC", 112.00, 6, "0.95", "B", 650,
        0.22, 700, 1010, "Alicia Moreno", 0.00, 0.04, 0.02),
    ItemDefinition("NF-P420", "Sewage ejector pump",
        "Pumps", "PLT-RAC", 265.00, 8, "0.98", "B", 320,
        0.25, 480, 610, "Alicia Moreno", 0.00, 0.03, -0.02),
    ItemDefinition("NF-V210", "Ball valve, 1 in. brass",
        "Valves", "PLT-JOL", 14.50, 3, "0.95", "A", 5200,
        0.10, 4200, 6900, "Ben Okafor", 0.02, 0.05, 0.01),
    ItemDefinition("NF-V215", "Ball valve, 2 in. brass",
        "Valves", "PLT-JOL", 31.00, 3, "0.95", "A", 2600,
        0.11, 2300, 3600, "Ben Okafor", 0.01, 0.06, 0.02),
    ItemDefinition("NF-V340", "Check valve, 2 in.",
        "Valves", "PLT-JOL", 42.00, 5, "0.95", "B", 900,
        0.18, 950, 1320, "Ben Okafor", 0.02, 0.03, -0.01),
    ItemDefinition("NF-V480", "Backflow preventer, 3/4 in.",
        "Valves", "PLT-JOL", 178.00, 10, "0.98", "C", 140,
        0.35, 260, 300, "Ben Okafor", -0.03, 0.15, 0.02),
    ItemDefinition("NF-C050", "Float switch",
        "Controls", "PLT-RAC", 22.00, 2, "0.95", "A", 3100,
        0.13, 2600, 3900, "Priya Shah", 0.02, 0.07, 0.00),
    ItemDefinition("NF-C120", "Duplex pump controller",
        "Controls", "PLT-RAC", 310.00, 9, "0.98", "C", 110,
        0.30, 190, 230, "Priya Shah", 0.06, 0.18, -0.05),
    ItemDefinition("NF-C200", "High-water alarm",
        "Controls", "PLT-RAC", 39.00, 3, "0.95", "B", 1250,
        0.16, 1100, 1700, "Priya Shah", 0.00, 0.05, 0.03),
    ItemDefinition("NF-C310", "Battery backup unit",
        "Controls", "PLT-RAC", 189.00, 7, "0.95", "B", 520,
        0.42, 260, 540, "Priya Shah", 0.12, 0.04, 0.00),
]
# fmt: on


def _monthly_shipments(rng: random.Random) -> dict[str, list[int]]:
    """Return 12 months of shipped units per item with each item's spread."""
    shipments: dict[str, list[int]] = {}
    for item in ITEMS:
        # A uniform draw with the requested coefficient of variation.
        half_width = item.demand_cv * math.sqrt(3)
        shipments[item.item_id] = [
            max(0, round(item.mean_monthly_units * (1 + half_width * (2 * rng.random() - 1))))
            for _ in HISTORY_MONTHS
        ]
    return shipments


def _plan_rows(rng: random.Random) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for item in ITEMS:
        for month in PLAN_MONTHS:
            noise = 1 + 0.03 * (2 * rng.random() - 1)
            base = item.mean_monthly_units * noise
            rows.append(
                {
                    "plan_line_id": f"PL-{month}-{item.item_id}",
                    "item_id": item.item_id,
                    "plan_month": month,
                    **{
                        name: round(base * (1 + bias))
                        for name, bias in zip(
                            PLAN_COLUMNS, (item.sales_bias, item.budget_bias, item.plant_bias)
                        )
                    },
                    "sales_owner": "Marcus Lee",
                    "finance_owner": "Hannah Brooks",
                    "plant_owner": next(
                        p["master_scheduler"] for p in PLANTS if p["plant_id"] == item.plant_id
                    ),
                }
            )
    return rows


def build_tables(
    shipments: dict[str, list[int]], plan_rows: list[dict[str, object]]
) -> dict[str, list[dict[str, object]]]:
    items = [
        {
            "item_id": item.item_id,
            "description": item.description,
            "product_family": item.product_family,
            "plant_id": item.plant_id,
            "abc_class": item.abc_class,
            "unit_cost_usd": f"{item.unit_cost_usd:.2f}",
            "lead_time_weeks": item.lead_time_weeks,
            "service_level_target": item.service_level_target,
            "safety_stock_units": item.safety_stock_units,
            "safety_stock_set_on": SAFETY_STOCK_SET_ON,
            "on_hand_units": item.on_hand_units,
            "inventory_as_of": INVENTORY_AS_OF,
            "planner": item.planner,
        }
        for item in ITEMS
    ]
    shipment_rows = [
        {
            "shipment_record_id": f"SH-{month}-{item.item_id}",
            "item_id": item.item_id,
            "ship_month": month,
            "shipped_units": shipments[item.item_id][index],
        }
        for item in ITEMS
        for index, month in enumerate(HISTORY_MONTHS)
    ]
    return {
        "plants.csv": PLANTS,
        "items.csv": items,
        "monthly_shipments.csv": shipment_rows,
        "plan_lines.csv": plan_rows,
    }


def _item_answer(item: ItemDefinition, history: list[int]) -> dict[str, object]:
    average = statistics.mean(history)
    lead_time_months = item.lead_time_weeks / WEEKS_PER_MONTH
    z = SERVICE_LEVEL_Z[item.service_level_target]
    recommended = math.ceil(z * statistics.stdev(history) * math.sqrt(lead_time_months))
    excess = item.safety_stock_units - recommended
    return {
        "item_id": item.item_id,
        "recommended_safety_stock_units": recommended,
        "current_safety_stock_units": item.safety_stock_units,
        "trapped_cash_usd": round(max(excess, 0) * item.unit_cost_usd, 2),
        "shortfall_units": max(-excess, 0),
        "days_of_supply": round(item.on_hand_units / (average * 12 / 365), 1),
    }


def expected_answers(
    shipments: dict[str, list[int]], plan_rows: list[dict[str, object]]
) -> dict[str, object]:
    """The numbers a correct build must show, computed with the tutorial's formula."""
    items = [_item_answer(item, shipments[item.item_id]) for item in ITEMS]
    family_of = {item.item_id: item.product_family for item in ITEMS}
    families: dict[tuple[str, str], dict[str, int]] = {}
    lines_out_of_agreement: list[str] = []
    for row in plan_rows:
        numbers = [int(str(row[name])) for name in PLAN_COLUMNS]
        if (max(numbers) - min(numbers)) / numbers[0] > PLAN_AGREEMENT_TOLERANCE:
            lines_out_of_agreement.append(str(row["plan_line_id"]))
        totals = families.setdefault(
            (family_of[str(row["item_id"])], str(row["plan_month"])), dict.fromkeys(PLAN_COLUMNS, 0)
        )
        for name, value in zip(PLAN_COLUMNS, numbers):
            totals[name] += value
    return {
        "items": items,
        "total_trapped_cash_usd": round(sum(float(str(i["trapped_cash_usd"])) for i in items), 2),
        "items_under_protected": [str(i["item_id"]) for i in items if i["shortfall_units"]],
        "plan_lines_out_of_agreement": sorted(lines_out_of_agreement),
        "family_month_totals": [
            {"product_family": family, "plan_month": month, **totals}
            for (family, month), totals in sorted(families.items())
        ],
    }


def _readme() -> str:
    return """# Lodge SIOP Review tutorial data

Fictional evaluation data for Northfield Flow Products, a mid-market maker of
pumps, valves, and pump controls with plants in Racine, WI and Joliet, IL.

- `plants.csv` - the two plants, their managers, master schedulers, and capacity.
- `items.csv` - twelve finished-good items with cost, lead time, service level,
  the safety stock the ERP holds today (set 2025-06-16), and on-hand inventory.
- `monthly_shipments.csv` - twelve months of shipped units per item
  (2025-12 through 2026-11).
- `plan_lines.csv` - the sales forecast, finance budget, and plant build plan
  for each item for 2027-01 through 2027-03.

Upload all four CSV files together from **Library -> New -> Upload files**, then
follow the walkthrough at
https://docs.lodgelabs.ai/walkthroughs/siop-review.
"""


def expected_outputs() -> dict[Path, bytes]:
    # Seeded so the downloads and checked numbers are reproducible; not used for security.
    rng = random.Random(RANDOM_SEED)  # nosec B311
    shipments = _monthly_shipments(rng)
    plan_rows = _plan_rows(rng)
    outputs = {
        OUTPUT_DIRECTORY / name: table_csv(rows).encode("utf-8")
        for name, rows in build_tables(shipments, plan_rows).items()
    }
    outputs[OUTPUT_DIRECTORY / "README.md"] = _readme().encode("utf-8")
    outputs[ARCHIVE_PATH] = deterministic_zip(outputs, FIXED_ZIP_TIMESTAMP)
    answers = expected_answers(shipments, plan_rows)
    outputs[EXPECTED_PATH] = (json.dumps(answers, indent=2) + "\n").encode("utf-8")
    return outputs


def main() -> int:
    return run_export_cli(expected_outputs, ROOT, __doc__)


if __name__ == "__main__":
    raise SystemExit(main())
