"""CMM inspection failures cause rework or scrap, and tool wear raises the failure rate."""

from __future__ import annotations

from cell_helpers import DAY, events, make_cell, ops_of_unit
from cellsim import FAMILIES, WorkOrder


def order() -> WorkOrder:
    return WorkOrder("WO-1", "bracket", 6, due_s=3 * DAY)


def test_reworked_part_returns_to_machining_then_inspection_and_ships():
    cell = make_cell([order()])
    cell.control.force_inspection_fail("WO-1-002", "rework")
    cell.run_until(3 * DAY)
    results = events(cell, "inspection_result", unit="WO-1-002")
    assert [r.data["attempt"] for r in results] == [1, 2]
    assert results[0].data["result"] == "FAIL" and results[0].data["disposition"] == "rework"
    ops = ops_of_unit(cell, "WO-1-002")
    assert ops == [
        "saw_cut",
        "mill_5ax",
        "deburr",
        "cmm_inspect",
        "mill_5ax",
        "deburr",
        "cmm_inspect",
        "pack",
    ]
    assert cell.wos["WO-1"].reworked == 1 and cell.wos["WO-1"].shipped == 6


def test_rework_pass_is_shorter_than_the_full_cycle():
    cell = make_cell([order()])
    cell.control.force_inspection_fail("WO-1-002", "rework")
    cell.run_until(3 * DAY)
    cycles = [
        e.data["cycle_s"] for e in events(cell, "cycle_completed", unit="WO-1-002", op="mill_5ax")
    ]
    assert cycles[1] < cycles[0] / 2


def test_scrapped_part_is_remade_and_the_order_still_ships_its_quantity():
    cell = make_cell([order()])
    cell.control.force_inspection_fail("WO-1-003", "scrap")
    cell.run_until(3 * DAY)
    wo = cell.wos["WO-1"]
    scrapped = [e.data["unit"] for e in events(cell, "part_moved", to="SCRAP")]
    assert "WO-1-003" in scrapped and wo.scrapped == len(scrapped)
    remakes = {e.data["unit"] for e in events(cell, "part_moved", source="STOCK")}
    assert len(remakes) == wo.scrapped and all(u.endswith("R") for u in remakes)
    assert (wo.shipped, wo.status) == (6, "COMPLETE")
    shipped = {e.data["unit"] for e in events(cell, "part_moved", to="SHIPPED")}
    (remade_and_shipped, *_) = sorted(remakes & shipped)
    ops = ops_of_unit(cell, remade_and_shipped)
    assert list(dict.fromkeys(ops)) == [op.name for op in FAMILIES["bracket"].ops]


def test_scrap_delays_completion_compared_with_a_clean_run():
    clean = make_cell([order()])
    clean.run_until(3 * DAY)
    scrapped = make_cell([order()])
    scrapped.control.force_inspection_fail("WO-1-003", "scrap")
    scrapped.run_until(3 * DAY)
    assert scrapped.wos["WO-1"].completed_s > clean.wos["WO-1"].completed_s


def test_inspection_result_carries_a_measurement_outside_tolerance_when_it_fails():
    cell = make_cell([order()])
    cell.control.force_inspection_fail("WO-1-001", "rework")
    cell.run_until(3 * DAY)
    fail, *_ = events(cell, "inspection_result", unit="WO-1-001")
    assert abs(fail.data["deviation_mm"]) > fail.data["tolerance_mm"]
    passed = [e for e in events(cell, "inspection_result") if e.data["result"] == "PASS"]
    assert all(abs(e.data["deviation_mm"]) <= e.data["tolerance_mm"] for e in passed)


def test_failed_inspection_reports_the_machine_that_cut_the_part():
    cell = make_cell([order()])
    cell.control.force_inspection_fail("WO-1-001", "rework")
    cell.run_until(3 * DAY)
    fail = events(cell, "inspection_result", unit="WO-1-001")[0]
    cut_on = events(cell, "cycle_completed", unit="WO-1-001", op="mill_5ax")[0].device
    assert fail.data["origin_machine"] == cut_on


def test_fresh_tools_fail_less_often_than_worn_tools():
    rates = {"fresh": [0, 0], "worn": [0, 0]}
    for seed in range(1, 9):
        cell = make_cell([WorkOrder("WO-1", "manifold", 48, due_s=40 * DAY)], seed=seed)
        cell.run_until(20 * DAY)
        for e in events(cell, "inspection_result", attempt=1):
            wear = e.data["tool_wear_pct"]
            bucket = "fresh" if wear < 30 else "worn" if wear > 70 else None
            if bucket:
                rates[bucket][0] += e.data["result"] == "FAIL"
                rates[bucket][1] += 1
    fresh, worn = (rates[k][0] / rates[k][1] for k in ("fresh", "worn"))
    assert rates["fresh"][1] > 40 and rates["worn"][1] > 40
    assert worn > fresh * 2
    assert FAMILIES["manifold"].cmm_fail_base < fresh + 0.05


def test_tool_changes_reset_wear():
    cell = make_cell([WorkOrder("WO-1", "manifold", 16, due_s=5 * DAY)])
    cell.run_until(5 * DAY)
    changes = events(cell, "tool_changed")
    assert changes and all(c.data["wear_pct_before"] >= 100 for c in changes)
    assert all(m.wear < 1.0 for m in cell.machines.values())
