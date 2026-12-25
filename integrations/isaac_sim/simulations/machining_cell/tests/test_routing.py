"""Parts travel their routing in order, and orders finish."""

from __future__ import annotations

import pytest

from cell_helpers import DAY, events, machine_states, make_cell, ops_of_unit
from cellsim import FAMILIES, WorkOrder


@pytest.mark.parametrize("family", sorted(FAMILIES))
def test_every_unit_visits_each_operation_in_routing_order(family):
    fam = FAMILIES[family]
    cell = make_cell([WorkOrder("WO-1", family, fam.batch_size, due_s=5 * DAY)], seed=3)
    cell.run_until(4 * DAY)
    expected = [op.name for op in fam.ops]
    for i in range(1, fam.batch_size + 1):
        seen = ops_of_unit(cell, f"WO-1-{i:03d}")
        first_visits = list(dict.fromkeys(seen))  # rework repeats operations, never reorders them
        assert first_visits == expected


def test_order_completes_with_all_parts_shipped_and_is_on_time(one_bracket_order):
    cell = make_cell(one_bracket_order)
    cell.run_until(3 * DAY)
    wo = cell.wos["WO-1"]
    assert (wo.status, wo.shipped) == ("COMPLETE", 6)
    assert wo.completed_s <= wo.due_s


def test_order_lifecycle_events_are_in_order(one_bracket_order):
    cell = make_cell(one_bracket_order)
    cell.run_until(3 * DAY)
    kinds = [e.kind for e in cell.log if e.kind.startswith("wo_") and e.data.get("wo") == "WO-1"]
    assert kinds[:3] == ["wo_released", "wo_material_received", "wo_started"]
    assert kinds[-1] == "wo_completed"
    assert kinds.count("wo_operation_completed") == len(FAMILIES["bracket"].ops)


def test_machines_report_run_idle_and_setup():
    cell = make_cell([WorkOrder("WO-1", "shaft", 6, due_s=3 * DAY)])
    cell.run_until(3 * DAY)
    seen = {s for _, s, _ in machine_states(cell, "LATHE1")}
    assert {"RUN", "IDLE", "SETUP"} <= seen


def test_part_counts_match_cycles_completed(one_bracket_order):
    cell = make_cell(one_bracket_order)
    cell.run_until(3 * DAY)
    assert cell.machines["VMC1"].part_count == len(events(cell, "cycle_completed", device="VMC1"))
    assert cell.machines["PACK1"].part_count == 6


def test_valve_body_uses_lathe_then_mill():
    cell = make_cell([WorkOrder("WO-1", "valve_body", 3, due_s=5 * DAY)])
    cell.run_until(4 * DAY)
    ran_on = {e.data["op"]: e.device for e in events(cell, "cycle_completed", unit="WO-1-001")}
    assert ran_on["turn"] == "LATHE1"
    assert ran_on["mill_5ax"] in ("VMC1", "VMC2")


def test_material_delay_holds_the_first_cut():
    wo = WorkOrder("WO-1", "bracket", 6, due_s=3 * DAY, material_ready_s=10 * 3600.0)
    cell = make_cell([wo])
    cell.run_until(3 * DAY)
    first_cut = min(e.t for e in events(cell, "cycle_started", device="SAW1"))
    received = events(cell, "wo_material_received")[0]
    assert received.t == 10 * 3600.0 and first_cut >= received.t
    assert received.data["delayed_s"] == 10 * 3600.0


def test_duplicate_or_invalid_orders_are_rejected(one_bracket_order):
    cell = make_cell(one_bracket_order)
    with pytest.raises(ValueError):
        cell.add_work_order(WorkOrder("WO-1", "bracket", 1, due_s=DAY))
    with pytest.raises(ValueError):
        cell.add_work_order(WorkOrder("WO-2", "gear", 1, due_s=DAY))
    with pytest.raises(ValueError):
        cell.add_work_order(WorkOrder("WO-3", "bracket", 0, due_s=DAY))


def test_late_order_is_flagged_at_its_due_time():
    cell = make_cell([WorkOrder("WO-1", "manifold", 8, due_s=2 * 3600.0)])
    cell.run_until(DAY)
    late = events(cell, "wo_late")
    assert len(late) == 1 and late[0].t == 2 * 3600.0
    assert cell.wos["WO-1"].completed_s > cell.wos["WO-1"].due_s
