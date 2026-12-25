"""Operators work shifts. A cobot-tended machine keeps cutting when nobody is on the floor."""

from __future__ import annotations

from cell_helpers import DAY, HOUR, events, make_cell
from cellsim import OPERATORS, WorkOrder
from cellsim.catalog import EPOCH_SECONDS_OF_DAY, SHIFT_HOURS
from cellsim.scenario import default_week

SHIFT_OF = {o.id: o.shift for o in OPERATORS}


def plant_hour(t: float) -> float:
    return ((EPOCH_SECONDS_OF_DAY + t) % DAY) / HOUR


def plant_day(t: float) -> int:
    return int((EPOCH_SECONDS_OF_DAY + t) // DAY) % 7


def busy_week():
    cell = make_cell(default_week(seed=7), seed=7)
    cell.run_until(9 * DAY)
    return cell


def test_operators_are_only_assigned_during_their_own_shift_on_weekdays():
    cell = busy_week()
    assigned = events(cell, "operator_assigned")
    assert len(assigned) > 100
    for e in assigned:
        lo, hi = SHIFT_HOURS[SHIFT_OF[e.data["operator"]]]
        assert lo <= plant_hour(e.t) < hi and plant_day(e.t) < 5


def test_an_operator_works_one_machine_at_a_time():
    cell = busy_week()
    held: dict[str, str] = {}
    for e in cell.log:
        if e.kind == "operator_assigned":
            assert e.data["operator"] not in held, f"{e.data['operator']} double-booked at {e.t}"
            held[e.data["operator"]] = e.device
        elif e.kind == "operator_released":
            assert held.pop(e.data["operator"]) == e.device


def test_manual_machines_wait_for_an_operator_overnight_and_resume_in_the_morning():
    cell = make_cell([WorkOrder("WO-1", "shaft", 60, due_s=5 * DAY, release_s=8 * HOUR)])
    cell.run_until(2 * DAY)
    waits = [
        e
        for e in events(cell, "machine_state", device="LATHE1")
        if e.data["reason"] == "waiting_operator"
    ]
    assert any(not 6 <= plant_hour(e.t) < 23 for e in waits)
    night_starts = [
        e.t
        for e in events(cell, "cycle_started", device="LATHE1")
        if plant_hour(e.t) >= 23.0 or plant_hour(e.t) < 6.0
    ]
    assert night_starts == []  # a lathe cycle needs a hand to load it, so none starts after hours


def test_cobot_tended_machine_keeps_cutting_through_the_night_without_an_operator():
    cell = make_cell([WorkOrder("WO-1", "manifold", 40, due_s=5 * DAY, release_s=8 * HOUR)])
    cell.run_until(2 * DAY)
    overnight = [
        e
        for e in events(cell, "cycle_started", device="VMC1")
        if plant_hour(e.t) >= 23.5 or plant_hour(e.t) < 5.5
    ]
    assert overnight, "VMC1 should load and cut parts with the plant empty"
    for e in overnight:
        assert not [
            a
            for a in events(cell, "operator_assigned", device="VMC1")
            if abs(a.t - e.t) < 1.0 and a.data["activity"] in ("load", "unload", "run")
        ]


def test_weekend_has_no_operators_on_shift():
    cell = make_cell([])
    assert cell.operators_on_shift(5 * DAY + 3 * HOUR) == []  # Saturday 09:00
    assert cell.operators_on_shift(0.0) == ["OP-A", "OP-B"]
    assert cell.operators_on_shift(9 * HOUR) == ["OP-C"]
