"""The scene's picture of the plant follows the event stream and nothing else."""

from __future__ import annotations

import math

import dims
from cell_helpers import DAY, make_cell
from cellsim import WorkOrder
from scene import layout
from scene.slots import SlotBook, all_location_slots
from scene.state import RobotPose, SceneModel, layout_route


class StraightLineRobot:
    """Stand-in kinematics: the gripper holds the part from 30% to 80% of the job."""

    def pose(self, job, p):
        holding = 0.3 <= p < 0.8
        a, b = (job.src, job.dst) if p < 0.5 else (job.dst, job.src)
        return RobotPose(None, (a[0], a[1], a[2] + 0.1), 1.0 if holding else 0.0, holding)


def feed(model, cell, until, step=1.0, robot=None):
    """Replay a run into the scene, frame by frame; returns {sim_t: FrameState}."""
    seen = len(cell.log)
    frames = {}
    t = cell.now
    while t < until:
        t += step
        cell.run_until(t)
        for ev in cell.log[seen:]:
            model.apply(ev)
        seen = len(cell.log)
        model.set_on_shift(cell.operators_on_shift())
        frames[t] = model.frame(t, 1 / 30, robot)
    return frames


def run_scene(order=None, until=4 * 3600.0, step=2.0):
    order = order or WorkOrder("WO-1", "bracket", 6, due_s=DAY)
    cell = make_cell([order], telemetry_period_s=60.0)
    model = SceneModel()
    return cell, model, feed(model, cell, until, step, StraightLineRobot())


def test_door_is_closed_while_cutting_and_open_while_loading_or_in_setup():
    cell, model, frames = run_scene(until=2 * 3600.0)
    states = {}
    for ev in cell.log:
        if ev.kind == "machine_state" and ev.device == "VMC1":
            states[ev.t] = (ev.data["state"], ev.data["reason"])
    run_t = next(t for t, (s, _) in states.items() if s == "RUN")
    setup_t = next(t for t, (s, _) in states.items() if s == "SETUP")
    settled = lambda t: min(frames, key=lambda f: abs(f - (t + 8.0)))  # noqa: E731
    assert frames[settled(run_t)].machines["VMC1"].door == 0.0
    assert frames[settled(setup_t)].machines["VMC1"].door == 1.0


def test_stack_light_and_screen_follow_state():
    assert layout.stack_lamps("RUN", "cycle") == {"G": True, "A": False, "R": False, "B": False}
    assert layout.stack_lamps("DOWN", "breakdown")["R"]
    assert layout.stack_lamps("DOWN", "planned_maintenance")["B"]
    assert layout.stack_lamps("SETUP", "changeover")["B"]
    assert layout.stack_lamps("IDLE", "waiting_operator")["A"]
    assert layout.screen_kind("DOWN", "breakdown") == "down"
    assert (
        layout.door_target("RUN", "cycle") == 0.0 and layout.door_target("DOWN", "breakdown") == 1.0
    )


def test_parts_rest_in_slots_above_the_floor_and_never_share_a_slot():
    cell, model, frames = run_scene(until=3 * 3600.0, step=5.0)
    last = frames[max(frames)]
    poses = [(round(p[0], 3), round(p[1], 3), round(p[2], 3)) for p, *_ in last.units.values()]
    assert poses and all(z >= 0.0 for _, _, z in poses)
    resting = [p for p, scale, *_ in last.units.values() if scale == 1.0]
    assert len({(round(p[0], 3), round(p[1], 3), round(p[2], 3)) for p in resting}) == len(resting)


def test_machined_flag_follows_the_machining_cycle():
    cell, model, _ = run_scene(until=3 * 3600.0, step=5.0)
    machined = {uid for uid, u in model.units.items() if u.machined}
    ran = {
        ev.data["unit"]
        for ev in cell.log
        if ev.kind == "cycle_completed" and ev.data["op"] == "mill_5ax"
    }
    assert machined == ran and machined


def test_cobot_job_starts_at_the_model_event_and_carries_the_part_between_trays():
    cell, model, frames = run_scene(until=2 * 3600.0, step=1.0)
    ev = next(e for e in cell.log if e.kind == "cobot_action" and e.data["action"] == "load")
    mid = ev.t + ev.data["duration_s"] * 0.5
    frame = frames[min(frames, key=lambda f: abs(f - mid))]
    assert frame.robot is not None and frame.robot.holding
    pose, scale, visible, *_ = frame.units[ev.data["unit"]]
    assert visible and pose[2] > layout.location_slots("WIP:vmc")[0][2]


def test_operator_walks_to_the_machine_it_is_assigned_and_works_there():
    cell, model, frames = run_scene(until=2 * 3600.0, step=1.0)
    op = model.operators["OP-A"]
    assert op.visible
    spot = layout.OPERATOR_SPOTS[op.machine]
    assert math.hypot(op.x - spot[0], op.y - spot[1]) < 1.0 or op.path


def test_off_shift_operators_are_hidden():
    model = SceneModel()
    model.set_on_shift(["OP-C"])
    model.frame(0.0, 1 / 30, None)
    assert [o.visible for o in model.operators.values()] == [False, False, True]


def test_overflow_hides_a_part_but_keeps_counting_it():
    book = SlotBook({"WIP:vmc": all_location_slots()["WIP:vmc"][:2]})
    assert book.take("WIP:vmc", "a") and book.take("WIP:vmc", "b")
    assert book.take("WIP:vmc", "c") is None
    assert book.occupancy("WIP:vmc") == (2, 2)


def test_slot_lists_match_the_tote_geometry():
    slots = all_location_slots()
    per_tote = len(dims.tote_part_offsets())
    assert len(slots["RACK_RAW"]) == 9 * per_tote
    assert len(slots["WIP:lathe"]) == 2 * per_tote
    assert len(slots["OUT:VMC1"]) == per_tote


def test_walking_routes_use_the_aisle_and_end_at_the_target():
    to_bench = layout_route((-0.1, -0.9), (15.5, -5.2))
    assert to_bench[-1] == (15.5, -5.2)
    assert all(y == -2.3 or x == 15.5 for x, y in to_bench)
    assert layout_route((1.0, 1.0), (1.0, 1.0)) == []


def test_every_model_location_is_known_to_the_scene():
    cell = make_cell([WorkOrder("WO-1", "valve_body", 3, due_s=DAY)], telemetry_period_s=3600.0)
    cell.control.force_inspection_fail("WO-1-001", "scrap")
    cell.run_until(2 * DAY)
    known = (
        set(all_location_slots())
        | set(layout.MACHINES)
        | set(layout.BENCHES)
        | {"SUPPLIER", "STOCK"}
    )
    for ev in cell.log:
        if ev.kind == "part_moved":
            assert ev.data["source"] in known | {"OUT:PACK1"} and ev.data["to"] in known


def test_settle_lands_everything_the_events_imply():
    cell = make_cell([WorkOrder("WO-1", "bracket", 6, due_s=DAY)], telemetry_period_s=60.0)
    model = SceneModel()
    seen = 0
    while cell.now < 1500.0:
        cell.run_until(cell.now + 5.0)
        for ev in cell.log[seen:]:
            model.apply(ev)
        seen = len(cell.log)
    model.settle()
    assert all(look.door == look.door_target for look in model.machines.values())
    assert not model.transfers and model.video_t == 0.0
    for op in model.operators.values():
        if op.machine:
            assert not op.path and (op.x, op.y) == layout.OPERATOR_SPOTS[op.machine][:2]
