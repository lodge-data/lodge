"""Agent control actions change what the cell does next, and bad requests are refused."""

from __future__ import annotations

from cell_helpers import DAY, HOUR, events, machine_states, make_cell
from cellsim import WorkOrder
from cellsim.policy import LookaheadPolicy


def contested_orders() -> list[WorkOrder]:
    return [
        WorkOrder("A", "manifold", 16, due_s=3 * DAY),
        WorkOrder("B", "manifold", 16, due_s=4 * DAY),
    ]


def run_contested(expedite: bool):
    cell = make_cell(contested_orders())
    cell.run_until(2 * HOUR)
    if expedite:
        assert cell.control.expedite("B", actor="test", reason="customer called").ok
    cell.run_until(5 * DAY)
    return cell


def test_expedite_finishes_the_expedited_order_sooner_and_the_other_later():
    base, rushed = run_contested(False), run_contested(True)
    assert rushed.wos["B"].completed_s < base.wos["B"].completed_s
    assert rushed.wos["A"].completed_s > base.wos["A"].completed_s


def test_expedite_is_reported_as_an_agent_action_and_a_priority_change():
    cell = run_contested(True)
    (action,) = events(cell, "agent_action")
    assert action.data["action"] == "expedite" and action.data["actor"] == "test"
    assert action.data["reason"] == "customer called" and action.data["ok"] is True
    (change,) = events(cell, "wo_priority_changed")
    assert change.data["wo"] == "B" and change.data["priority"] == 1


def test_expedite_makes_a_machine_pick_the_expedited_job_before_the_earlier_due_one():
    def a_cycles_before_first_b(cell) -> int:
        cycles = events(cell, "cycle_started", op="mill_5ax")
        first_b = min(e.t for e in cycles if e.data["wo"] == "B")
        return sum(1 for e in cycles if e.data["wo"] == "A" and e.t < first_b)

    assert a_cycles_before_first_b(run_contested(True)) < a_cycles_before_first_b(
        run_contested(False)
    )


def wait_until_waiting(cell, wo_ids):
    t = 0.0
    while t < 3 * DAY:
        t += 600.0
        cell.run_until(t)
        if set(wo_ids) <= {task.wo_id for task in cell.queues["vmc"]}:
            return
    raise AssertionError(f"{wo_ids} never waited together")


def three_orders():
    return [
        WorkOrder("A", "manifold", 16, due_s=3 * DAY),
        WorkOrder("B", "manifold", 16, due_s=4 * DAY),
        WorkOrder("C", "bracket", 12, due_s=5 * DAY),
    ]


def first_mill_start(cell, wo_id):
    return min(e.t for e in events(cell, "cycle_started", wo=wo_id, op="mill_5ax"))


def test_resequence_puts_the_named_order_ahead_of_an_earlier_due_date():
    base = make_cell(three_orders())
    wait_until_waiting(base, ["B", "C"])
    base.run_until(5 * DAY)
    cell = make_cell(three_orders())
    wait_until_waiting(cell, ["B", "C"])
    result = cell.control.resequence("vmc", ["C", "B"], actor="test")
    cell.run_until(5 * DAY)
    assert result.ok
    assert first_mill_start(cell, "C") < first_mill_start(base, "C") - 3 * HOUR
    assert first_mill_start(cell, "C") < first_mill_start(cell, "B")


def test_move_job_pins_the_waiting_batch_to_the_chosen_machine():
    base = make_cell(three_orders())
    wait_until_waiting(base, ["B", "C"])
    base.run_until(5 * DAY)
    cell = make_cell(three_orders())
    wait_until_waiting(cell, ["B", "C"])
    assert cell.control.move_job("C", "VMC1").ok
    cell.run_until(5 * DAY)

    def devices_for_first_batch(c):
        runs = events(c, "cycle_started", wo="C", op="mill_5ax")
        return {e.device for e in runs if e.data["unit"] in {f"C-{i:03d}" for i in range(1, 7)}}

    assert devices_for_first_batch(cell) == {"VMC1"}
    assert devices_for_first_batch(base) != {"VMC1"}


def test_scheduled_maintenance_takes_the_machine_down_at_a_unit_boundary_and_resets_wear():
    cell = make_cell([WorkOrder("WO-1", "bracket", 6, due_s=3 * DAY)])
    assert cell.control.schedule_maintenance("VMC1", 4000.0, 1800.0).ok
    cell.run_until(3 * DAY)
    downs = [(t, r) for t, s, r in machine_states(cell, "VMC1") if s == "DOWN"]
    assert downs == [(4500.0, "planned_maintenance")]  # waits for the cycle running at 4000 s
    (done,) = events(cell, "maintenance_completed")
    assert done.t == 4500.0 + 1800.0
    assert events(cell, "maintenance_scheduled")[0].data["duration_s"] == 1800.0


def test_scheduled_maintenance_avoids_a_breakdown_that_would_otherwise_occur():
    def first_vmc1_breakdown(seed: int, maintain_at: float | None):
        cell = make_cell([WorkOrder("W", "manifold", 16, due_s=9 * DAY)], seed=seed)
        if maintain_at is not None:
            cell.control.schedule_maintenance("VMC1", maintain_at, 1800.0)
        cell.run_until(2 * DAY)
        hits = [e.t for e in events(cell, "breakdown", device="VMC1")]
        return hits[0] if hits else None

    for seed in range(1, 80):
        broke = first_vmc1_breakdown(seed, None)
        if broke is not None and broke < 12 * HOUR:
            assert first_vmc1_breakdown(seed, max(broke - 1800.0, 0.0)) != broke
            return
    raise AssertionError("no seed produced an early VMC1 breakdown to prevent")


def test_bad_requests_are_refused_without_changing_the_cell():
    cell = make_cell([WorkOrder("A", "bracket", 6, due_s=DAY)])
    cell.run_until(HOUR)
    refused = [
        cell.control.expedite("NOPE"),
        cell.control.move_job("A", "NOPE"),
        cell.control.move_job("NOPE", "VMC1"),
        cell.control.resequence("vmc", ["NOPE"]),
        cell.control.resequence("not_a_class", ["A"]),
        cell.control.schedule_maintenance("NOPE", 0, 10),
        cell.control.schedule_maintenance("VMC1", 0, 0),
    ]
    assert not any(r.ok for r in refused)
    assert [e.data["ok"] for e in events(cell, "agent_action")] == [False] * len(refused)
    assert cell.wos["A"].priority == 0


def test_cannot_expedite_twice():
    cell = make_cell([WorkOrder("A", "bracket", 6, due_s=DAY)])
    assert cell.control.expedite("A").ok
    assert not cell.control.expedite("A").ok


def shaft_contention(with_policy: bool):
    cell = make_cell(
        [WorkOrder("A", "shaft", 18, due_s=2000.0), WorkOrder("B", "shaft", 6, due_s=2400.0)],
        cycle_scale=0.25,
    )
    policy = LookaheadPolicy(cell, period_s=120.0)
    t = 0.0
    while t < 2 * HOUR:
        t += 30.0
        cell.run_until(t)
        if with_policy:
            policy.step()
    return cell


def test_forecasting_dispatcher_expedites_the_short_order_that_cuts_total_tardiness():
    plain, managed = shaft_contention(False), shaft_contention(True)
    (action,) = [e for e in events(managed, "agent_action") if e.data["action"] == "expedite"]
    assert action.data["actor"] == "dispatcher-forecast" and action.data["args"] == {"wo": "B"}
    assert "cuts total tardiness" in action.data["reason"]
    assert managed.wos["B"].completed_s < plain.wos["B"].completed_s
    # The forecast is an expectation, not a promise: it played a different random future, so the
    # real total tardiness is allowed to differ from what it predicted.
    assert managed.wos["A"].completed_s > plain.wos["A"].completed_s


def test_forecasting_dispatcher_does_not_see_faults_the_real_cell_is_about_to_have():
    cell = make_cell([WorkOrder("A", "shaft", 6, due_s=DAY)])
    cell.control.inject_breakdown("LATHE1", 10.0, 600.0)
    cell.control.force_inspection_fail("A-001", "scrap")
    copy = LookaheadPolicy(cell).forecast_copy()
    assert all(m.forced_fail_at is None for m in copy.machines.values())
    assert copy.forced_inspection == {} and cell.forced_inspection
    assert copy.seed != cell.seed
