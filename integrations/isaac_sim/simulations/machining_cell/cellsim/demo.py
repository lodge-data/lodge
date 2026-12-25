"""The proof scenario: a compressed shift with a breakdown, an inspection failure, an agent action.

Cycle times run at a quarter of real length (`cycle_scale`) so the story fits a short clip. The
breakdown and the inspection failure are injected faults, the expedite is the forecasting
dispatcher's own decision. Fictional customers and part numbers only.
"""

from __future__ import annotations

from dataclasses import dataclass

from cellsim.engine import Cell
from cellsim.policy import LookaheadPolicy
from cellsim.types import WorkOrder

CYCLE_SCALE = 0.25
HOUR = 3600.0


@dataclass(frozen=True)
class DemoPlan:
    breakdown_machine: str = "VMC2"
    breakdown_at_s: float = 2300.0
    breakdown_repair_s: float = 420.0
    failed_unit: str = "WO-2101-002"
    window_start_s: float = 2290.0
    window_s: float = 1060.0


def demo_orders() -> list[WorkOrder]:
    return [
        WorkOrder(
            "WO-2101",
            "manifold",
            20,
            due_s=3400.0,
            customer="Meridian Fluid Power",
            part_no="LP-4410",
        ),
        WorkOrder(
            "WO-2102",
            "manifold",
            4,
            due_s=4000.0,
            release_s=2100.0,
            customer="Hartwell Defense Systems",
            part_no="LP-7731",
        ),
        WorkOrder(
            "WO-2103",
            "shaft",
            3,
            due_s=9000.0,
            release_s=1500.0,
            customer="Ironwood Equipment",
            part_no="LP-2208",
        ),
    ]


def demo_cell(
    seed: int = 31, plan: DemoPlan | None = None, telemetry_period_s: float = 5.0
) -> tuple[Cell, LookaheadPolicy, DemoPlan]:
    plan = plan or DemoPlan()
    cell = Cell(seed=seed, cycle_scale=CYCLE_SCALE, telemetry_period_s=telemetry_period_s)
    for wo in demo_orders():
        cell.add_work_order(wo)
    cell.control.inject_breakdown(
        plan.breakdown_machine, plan.breakdown_at_s, plan.breakdown_repair_s
    )
    cell.control.force_inspection_fail(plan.failed_unit, "rework")
    return cell, LookaheadPolicy(cell, period_s=60.0), plan
