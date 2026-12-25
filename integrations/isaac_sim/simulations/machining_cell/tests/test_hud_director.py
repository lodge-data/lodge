"""Overlay text, camera direction and playback speed all come from events."""

from __future__ import annotations

from PIL import Image

from cell_helpers import DAY, events, make_cell
from cellsim import Event, WorkOrder
from scene.director import Director, SpeedPolicy, blend_shots
from scene.hud import Hud, format_event
from scene.layout import SHOTS


def test_hud_lines_are_derived_from_event_data():
    cell = make_cell([WorkOrder("WO-1", "bracket", 6, due_s=DAY)])
    cell.control.inject_breakdown("VMC1", 3000.0, 600.0)
    cell.control.force_inspection_fail("WO-1-002", "rework")
    cell.run_until(DAY)
    cell.control.expedite("WO-1", actor="tester", reason="because")
    lines = {ev.kind: format_event(ev) for ev in cell.log if format_event(ev)}
    assert lines["breakdown"][0] == "alert" and "VMC1 DOWN" in lines["breakdown"][1]
    assert "WO-1-002 FAIL" in next(
        t
        for s, t in (
            format_event(e)
            for e in events(cell, "inspection_result", unit="WO-1-002")
            if format_event(e)
        )
    )
    assert lines["agent_action"][1].startswith("AGENT tester expedite WO-1")
    assert format_event(Event(1, 0.0, "telemetry", "VMC1", {})) is None


def test_hud_draws_without_inventing_text():
    hud = Hud(640, 360)
    cell = make_cell([WorkOrder("WO-1", "bracket", 6, due_s=DAY)])
    cell.run_until(3 * 3600.0)
    for ev in cell.log:
        hud.apply(ev)
    image = hud.draw(
        Image.new("RGB", (640, 360), (20, 20, 20)), "clock", 3.0, {"WIP:vmc": 2}, ["WIP:vmc"]
    )
    assert image.size == (640, 360) and image.getbbox() is not None
    assert set(hud.state) >= {"VMC1", "SAW1", "CMM1"}


def test_director_cuts_to_the_robot_and_back_to_a_wide_shot():
    d = Director()
    cell = make_cell([WorkOrder("WO-1", "bracket", 6, due_s=DAY)])
    cell.run_until(4000.0)
    load = next(e for e in cell.log if e.kind == "cobot_action")
    d.on_event(load)
    for _ in range(60):
        _, shot, _ = d.update(load.t + 1.0, 1 / 30)
    assert shot.name == "robot"
    for _ in range(90):
        _, shot, _ = d.update(load.t + 600.0, 1 / 30)
    assert shot.name in ("wide", "overview", "benches")


def test_higher_priority_event_keeps_the_camera_over_a_later_routine_one():
    d = Director()
    d.on_event(Event(1, 100.0, "agent_action", None, {}))
    d.on_event(Event(2, 101.0, "cobot_action", "COBOT1", {"duration_s": 10.0}))
    assert d.hold.shot == "overview"


def test_speed_slows_around_events_and_recovers():
    p = SpeedPolicy(slow=3.0, fast=90.0)
    assert p.speed(0.0) == 90.0
    p.on_event(Event(1, 100.0, "breakdown", "VMC2", {}))
    assert p.speed(105.0) == 3.0 and p.speed(130.0) == 90.0


def test_blend_reaches_the_target_shot():
    a, b = SHOTS["wide"], SHOTS["robot"]
    eye, target, focal = blend_shots(a, b, 1.0, 0.0)
    assert focal == b.focal_mm and all(abs(x - y) < 0.5 for x, y in zip(eye, b.eye))


def test_overlay_can_be_hidden_and_event_lines_fade():
    cell = make_cell([WorkOrder("WO-1", "bracket", 6, due_s=DAY)])
    cell.control.expedite("WO-1", actor="tester", reason="x")
    hud = Hud(640, 360, "off")
    for ev in cell.log:
        hud.apply(ev)
    frame = Image.new("RGB", (640, 360), (40, 40, 40))
    assert hud.draw(frame, "clock", 1.0, {}, [], 0.0) is frame  # off: untouched
    hud.mode = "minimal"
    fresh = hud.draw(frame, "clock", 1.0, {}, [], 1.0)
    faded = hud.draw(frame, "clock", 1.0, {}, [], 30.0)
    assert fresh.tobytes() != frame.tobytes()
    bottom = (0, 300, 400, 360)
    assert fresh.crop(bottom).tobytes() != faded.crop(bottom).tobytes()
    assert faded.crop(bottom).tobytes() == frame.crop(bottom).tobytes()  # the line is gone
