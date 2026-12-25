"""Breakdowns stop machines, delay orders, and resume the interrupted cycle."""

from __future__ import annotations

from cell_helpers import DAY, events, machine_states, make_cell
from cellsim import WorkOrder

ORDER = WorkOrder("WO-1", "bracket", 6, due_s=3 * DAY)
BREAKDOWN_AT, REPAIR_S = 4000.0, 3600.0


def run_with_breakdown():
    cell = make_cell([ORDER])
    cell.control.inject_breakdown("VMC1", BREAKDOWN_AT, REPAIR_S)
    cell.run_until(3 * DAY)
    return cell


def test_breakdown_takes_the_machine_down_for_the_repair_time():
    cell = run_with_breakdown()
    down = [(t, r) for t, s, r in machine_states(cell, "VMC1") if s == "DOWN"]
    assert len(down) == 1 and down[0][1] == "breakdown"
    assert down[0][0] == BREAKDOWN_AT
    after = [t for t, s, _ in machine_states(cell, "VMC1") if t > BREAKDOWN_AT]
    assert after[0] == BREAKDOWN_AT + REPAIR_S


def test_breakdown_and_repair_are_reported_with_downtime():
    cell = run_with_breakdown()
    (breakdown,) = events(cell, "breakdown")
    (repaired,) = events(cell, "repaired")
    assert breakdown.device == "VMC1" and breakdown.data["wo"] == "WO-1"
    assert repaired.t - breakdown.t == REPAIR_S == repaired.data["downtime_s"]


def test_no_cycle_starts_on_a_machine_while_it_is_down():
    cell = run_with_breakdown()
    starts = [e.t for e in events(cell, "cycle_started", device="VMC1")]
    assert not [t for t in starts if BREAKDOWN_AT < t < BREAKDOWN_AT + REPAIR_S]


def test_interrupted_cycle_resumes_and_finishes_exactly_one_repair_later():
    baseline = make_cell([ORDER])
    baseline.run_until(3 * DAY)
    cell = run_with_breakdown()
    assert events(cell, "breakdown")[0].data["wo"] == "WO-1"
    delays = [
        a.t - b.t
        for a, b in zip(
            events(cell, "cycle_completed", device="VMC1"),
            events(baseline, "cycle_completed", device="VMC1"),
        )
    ]
    # the first part finished before the fault, the second was cut in half and resumed
    assert delays[0] == 0.0
    assert delays[1:] == [REPAIR_S] * 5


def test_breakdown_delays_the_order():
    baseline = make_cell([ORDER])
    baseline.run_until(3 * DAY)
    cell = run_with_breakdown()
    assert cell.wos["WO-1"].completed_s >= baseline.wos["WO-1"].completed_s + REPAIR_S
    assert cell.wos["WO-1"].shipped == 6


def test_work_flows_to_the_sibling_machine_when_one_is_down():
    orders = [WorkOrder("WO-1", "manifold", 16, due_s=5 * DAY)]
    cell = make_cell(orders)
    cell.control.inject_breakdown("VMC1", 9000.0, 4 * 3600.0)
    cell.run_until(5 * DAY)
    during = [
        e
        for e in events(cell, "cycle_started", device="VMC2")
        if 9000.0 < e.t < 9000.0 + 4 * 3600.0
    ]
    assert during and cell.wos["WO-1"].status == "COMPLETE"


def test_natural_breakdowns_occur_over_a_long_run_and_are_repeatable():
    def run():
        cell = make_cell(
            [
                WorkOrder(f"WO-{i}", "shaft", 30, due_s=40 * DAY, release_s=i * DAY)
                for i in range(1, 12)
            ]
        )
        cell.run_until(30 * DAY)
        return [(e.device, e.t) for e in events(cell, "breakdown")]

    first = run()
    assert first and first == run()
