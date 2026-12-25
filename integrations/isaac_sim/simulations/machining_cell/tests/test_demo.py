"""The proof scenario tells its story: breakdown, agent action that changes the robot's next
pick, then an inspection failure, all inside the captured window."""

from __future__ import annotations

from cell_helpers import events
from cellsim.demo import DemoPlan, demo_cell


def run(with_agent: bool, seed: int = 32):
    cell, policy, plan = demo_cell(seed)
    end = plan.window_start_s + plan.window_s
    while cell.now < end:
        cell.run_until(min(cell.now + 15.0, end))
        if with_agent:
            policy.step()
    return cell, plan


def in_window(plan: DemoPlan, ev) -> bool:
    return plan.window_start_s <= ev.t <= plan.window_start_s + plan.window_s


def test_window_contains_a_breakdown_an_agent_action_and_an_inspection_failure():
    cell, plan = run(True)
    breakdown = [e for e in events(cell, "breakdown") if in_window(plan, e)]
    agent = [e for e in events(cell, "agent_action") if in_window(plan, e)]
    failed = [e for e in events(cell, "inspection_result", result="FAIL") if in_window(plan, e)]
    assert [e.device for e in breakdown] == [plan.breakdown_machine]
    assert [e.data["args"] for e in agent] == [{"wo": "WO-2102"}]
    assert [e.data["unit"] for e in failed] == [plan.failed_unit]


def test_the_expedite_changes_which_part_the_cobot_loads_next():
    agent, plan = run(True)
    plain, _ = run(False)

    def next_load_after(cell, t):
        loads = [e for e in events(cell, "cobot_action", action="load") if e.t > t]
        return loads[0].data["unit"]

    t0 = plan.window_start_s + 300.0
    assert next_load_after(agent, t0) == "WO-2102-001"
    assert next_load_after(plain, t0) == "WO-2101-009"


def test_the_failed_part_is_reworked_not_lost():
    cell, plan = run(True)
    cell.run_until(plan.window_start_s + 4000.0)
    reworked = [e for e in events(cell, "part_moved", unit=plan.failed_unit)]
    assert any(e.data["to"] == "WIP:vmc" for e in reworked)
    assert cell.wos["WO-2101"].reworked >= 1
