#!/usr/bin/env python3
"""Run the machining cell: factory model in, Isaac scene and Lodge-shaped event stream out.

    # model only (no Isaac): a week of events as JSONL
    python run_cell.py --model-only --scenario week --hours 120 --events-jsonl week.jsonl

    # Isaac Sim 6 smoke run: build the scene, play a short stretch, check scene against model
    isaacsim-python run_cell.py --headless --smoke --events-jsonl ev.jsonl \
        --evidence-jsonl evid.jsonl

    # the proof clip: scripted shift with breakdown, inspection failure and agent action
    isaacsim-python run_cell.py --headless --scenario demo --capture-dir frames --fps 30

The factory model (cellsim) is the only source of truth. The scene reads its events and the
overlay text comes from them; nothing about the plant is typed into the renderer.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from cellsim import Cell, HttpSink, JsonlSink, MqttSink, Publisher  # noqa: E402
from cellsim.demo import DemoPlan, demo_cell  # noqa: E402
from cellsim.events import set_epoch  # noqa: E402
from cellsim.policy import LookaheadPolicy  # noqa: E402
from cellsim.scenario import default_week  # noqa: E402
from scene.director import Director, SpeedPolicy, blend_shots  # noqa: E402

DEFAULT_ASSETS = Path.home() / "lodge-film-work" / "machining-cell" / "assets"
WIP_PANEL = [
    "RACK_RAW",
    "WIP:vmc",
    "WIP:lathe",
    "WIP:deburr",
    "WIP:cmm",
    "WIP:pack",
    "SHIPPED",
    "SCRAP",
]
POLICY_STEP_S = 15.0


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    p.add_argument("--scenario", choices=("demo", "week"), default="demo")
    p.add_argument("--seed", type=int, default=32)
    p.add_argument("--hours", type=float, default=4.0, help="week scenario: simulated hours to run")
    p.add_argument(
        "--cycle-scale", type=float, default=None, help="week scenario: 1.0 = real times"
    )
    p.add_argument("--no-agent", action="store_true", help="do not run the forecasting dispatcher")
    p.add_argument("--model-only", action="store_true", help="run the factory model without Isaac")
    p.add_argument("--headless", action="store_true")
    p.add_argument("--smoke", action="store_true", help="short low-resolution run with checks")
    p.add_argument("--assets", type=Path, default=DEFAULT_ASSETS)
    p.add_argument(
        "--events-jsonl", type=Path, help="every event as the message a plant would send"
    )
    p.add_argument("--evidence-jsonl", type=Path, help="what the scene did and whether it agreed")
    p.add_argument("--mqtt-host", help="also publish every message to this MQTT broker")
    p.add_argument("--mqtt-port", type=int, default=1883)
    p.add_argument(
        "--intake-url",
        default=os.environ.get("LODGE_INTAKE_URL"),
        help="Lodge base URL: POST every message to its machine intake (env LODGE_INTAKE_URL)",
    )
    p.add_argument(
        "--intake-token",
        default=os.environ.get("LODGE_INTAKE_TOKEN"),
        help="the source's mti_ token (env LODGE_INTAKE_TOKEN, preferred: argv is visible in ps)",
    )
    p.add_argument("--anchor-now", action="store_true", help="timestamp events from the wall clock")
    p.add_argument(
        "--capture-dir", type=Path, help="write PNG frames here (offline real-time render)"
    )
    p.add_argument("--fps", type=int, default=30)
    p.add_argument("--width", type=int, default=1920)
    p.add_argument("--height", type=int, default=1080)
    p.add_argument(
        "--speed",
        default="adaptive",
        help="simulated seconds per video second: a number, or 'adaptive' (default)",
    )
    p.add_argument("--slow", type=float, default=3.0, help="adaptive: speed near events")
    p.add_argument("--fast", type=float, default=140.0, help="adaptive: speed between events")
    p.add_argument(
        "--render-mode",
        default="RaytracedLighting",
        choices=("RaytracedLighting", "RealTimePathTracing"),
    )
    p.add_argument("--subframes", type=int, default=4)
    p.add_argument(
        "--render-every",
        type=int,
        default=1,
        help="render and save every Nth frame; 0 never renders (evidence-only run)",
    )
    p.add_argument("--light-scale", type=float, default=1.0)
    p.add_argument("--max-frames", type=int, default=100000)
    p.add_argument("--shot", help="hold one named camera shot (see scene/layout.py SHOTS)")
    p.add_argument("--follow", help="debug: chase-cam an operator id (OP-A, OP-B, OP-C)")
    p.add_argument("--no-people", action="store_true")
    p.add_argument(
        "--hud",
        choices=("full", "minimal", "off"),
        default="full",
        help="overlay: full, minimal (clock and event lines) or off for clean film frames",
    )
    p.add_argument("--no-hud", action="store_true", help="same as --hud off")
    return p.parse_args(argv)


def build_cell(args: argparse.Namespace) -> tuple[Cell, LookaheadPolicy | None, DemoPlan]:
    if args.scenario == "demo":
        cell, policy, plan = demo_cell(args.seed)
    else:
        cell = Cell(
            seed=args.seed,
            cycle_scale=args.cycle_scale or 1.0,
            telemetry_period_s=30.0,
            record=False,
        )
        for wo in default_week(seed=args.seed):
            cell.add_work_order(wo)
        policy = LookaheadPolicy(cell, period_s=300.0, horizon_s=5 * 86400.0)
        plan = DemoPlan(window_start_s=0.0, window_s=args.hours * 3600.0)
    if args.smoke:
        plan = replace(plan, window_s=min(plan.window_s, 150.0))
    return cell, None if args.no_agent else policy, plan


def attach_sinks(args: argparse.Namespace, cell: Cell) -> list:
    sinks = []
    if args.events_jsonl:
        sinks.append(JsonlSink(args.events_jsonl))
    if args.mqtt_host:
        sinks.append(MqttSink(args.mqtt_host, args.mqtt_port))
    if args.intake_url or args.intake_token:
        if not (args.intake_url and args.intake_token):
            raise SystemExit("HTTP mode needs both --intake-url and --intake-token (or the env)")
        sinks.append(HttpSink(args.intake_url, args.intake_token))
    if sinks:
        cell.listeners.append(Publisher(sinks))
    return sinks


def advance_to(cell: Cell, policy: LookaheadPolicy | None, target: float) -> None:
    """Advance the model, letting the dispatcher act every POLICY_STEP_S of simulated time."""
    while cell.now < target - 1e-9:
        cell.run_until(min(cell.now + POLICY_STEP_S, target))
        if policy is not None:
            policy.step()


def summarize(cell: Cell, frames: int, wall_s: float, extra: dict) -> dict:
    return {
        "sim_end_s": round(cell.now, 1),
        "frames": frames,
        "wall_s": round(wall_s, 1),
        "model": cell.summary(),
        **extra,
    }


def run_model_only(args: argparse.Namespace, cell: Cell, policy, plan: DemoPlan) -> int:
    start = time.time()
    end = plan.window_start_s + plan.window_s
    advance_to(cell, policy, end)
    cell.close()
    print("RUN_DONE " + json.dumps(summarize(cell, 0, time.time() - start, {})), flush=True)
    return 0


def run_isaac(args: argparse.Namespace, cell: Cell, policy, plan: DemoPlan) -> int:
    sys.path.insert(0, str(HERE.parents[2] / "landing" / "tools" / "plant-twin"))
    from isaacsim import SimulationApp

    width, height = (640, 360) if args.smoke else (args.width, args.height)
    app = SimulationApp(
        {
            "headless": args.headless,
            "width": width,
            "height": height,
            "renderer": "RaytracedLighting",
        }
    )
    import numpy as np
    import omni.usd
    from common import ROOT, StageKit  # plant-twin helpers, importable once Kit is running

    from scene import usd_build
    from scene.apply import SceneApplier
    from scene.evidence import Evidence
    from scene.frames import FrameGrabber
    from scene.hud import Hud
    from scene.people import PeopleRig
    from scene.robot import RobotRig
    from scene.state import SceneModel

    ctx = omni.usd.get_context()
    ctx.new_stage()
    for _ in range(10):
        app.update()
    stage = ctx.get_stage()
    handles = usd_build.build_stage(stage, StageKit(stage), args.assets, args.light_scale)
    robot = RobotRig(handles, ROOT)
    people = None if args.no_people else PeopleRig(handles, ROOT)
    evidence = Evidence(args.evidence_jsonl)
    evidence.record(
        "scene_built",
        machines=sorted(handles.machines),
        people=bool(people),
        robot_zero_pose_error_m=robot.zero_pose_error_m,
        assets=str(args.assets),
    )

    scene = SceneModel()
    hud = Hud(width, height, "off" if args.no_hud else args.hud)
    director = Director((args.shot,), locked=True) if args.shot else Director()
    speed = SpeedPolicy(args.slow, args.fast)

    def on_event(ev) -> None:
        scene.apply(ev)
        hud.apply(ev)
        director.on_event(ev)
        speed.on_event(ev)
        if ev.kind in (
            "cobot_action",
            "breakdown",
            "repaired",
            "inspection_result",
            "agent_action",
        ):
            evidence.record(
                "scene_event", seq=ev.seq, sim_t=round(ev.t, 1), event=ev.kind, device=ev.device
            )

    # pre-roll: the plant runs, the scene follows, nothing is rendered
    cell.listeners.append(on_event)
    advance_to(cell, policy, plan.window_start_s)
    scene.settle()
    scene.set_on_shift(cell.operators_on_shift())
    scene.on_job = robot.plan
    hud.clear()
    applier = SceneApplier(handles, robot, people, evidence)

    grabber = None
    if args.render_every:
        grabber = FrameGrabber(app, ctx, handles, width, height, args.render_mode, args.subframes)
        grabber.place(*_first_view(director, blend_shots))
        print("WARMUP steps", grabber.warm(), flush=True)

    fixed = None if args.speed == "adaptive" else float(args.speed)
    end = plan.window_start_s + plan.window_s
    dt, frame, saved, start = 1.0 / args.fps, 0, 0, time.time()
    brightness = None
    while cell.now < end and frame < args.max_frames and app.is_running():
        spd = fixed if fixed is not None else speed.speed(cell.now)
        _advance_frame(cell, policy, spd * dt, speed, fixed)
        scene.set_on_shift(cell.operators_on_shift())
        state = scene.frame(cell.now, dt, robot)
        applier.apply(state, scene.video_t, dt)
        evidence.check_agreement(cell.now, state)
        a, b, u = director.update(cell.now, dt)
        if grabber is not None and frame % args.render_every == 0:
            if args.follow:
                op = state.operators[args.follow]
                eye = (op.x + 2.6, op.y - 3.2, 1.6)
                grabber.place(eye, (op.x, op.y, 1.0), 40.0)
            else:
                grabber.place(*blend_shots(a, b, u, scene.video_t))
            app.update()
            image = grabber.grab()
            brightness = float(np.asarray(image).mean())
            image = hud.draw(image, _clock(cell.now), spd, scene.counts, WIP_PANEL, scene.video_t)
            if args.capture_dir:
                grabber.save(image, args.capture_dir / f"frame_{frame:05d}.png")
                saved += 1
        elif grabber is None:
            app.update()
        if args.capture_dir is None and fixed is not None and not args.smoke:
            _pace(start, frame, dt)
        frame += 1
    cell.close()
    summary = evidence.close(
        {
            "frames": frame,
            "saved": saved,
            "last_frame_mean_brightness": brightness,
            **summarize(cell, frame, time.time() - start, {}),
        }
    )
    print("RUN_DONE " + json.dumps(summary), flush=True)
    app.close()
    dark = grabber is not None and (brightness is None or brightness < 2.0)
    return 1 if summary["mismatches"] or frame == 0 or dark else 0


def _advance_frame(cell: Cell, policy, budget_s: float, speed, fixed) -> None:
    """Advance up to budget_s, but stop early when an event asks for slow motion so the frame
    that shows the start of a robot move is not skipped over at fast-forward speed."""
    target = cell.now + budget_s
    while cell.now < target - 1e-9:
        was_slow = fixed is None and speed.speed(cell.now) < speed.fast
        advance_to(cell, policy, min(cell.now + 1.0, target))
        if fixed is None and not was_slow and speed.speed(cell.now) < speed.fast:
            return


def _first_view(director, blend_shots):
    a, b, u = director.update(0.0, 1.0)
    return blend_shots(a, b, u, 0.0)


def _clock(sim_now: float) -> str:
    from cellsim.events import iso_time

    return iso_time(sim_now).replace("T", " ").replace("Z", "")[:19]


def _pace(start: float, frame: int, dt: float) -> None:
    ahead = start + (frame + 1) * dt - time.time()
    if ahead > 0:
        time.sleep(ahead)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.anchor_now:
        set_epoch(datetime.now(timezone.utc))
    cell, policy, plan = build_cell(args)
    sinks = attach_sinks(args, cell)
    try:
        if args.model_only:
            return run_model_only(args, cell, policy, plan)
        return run_isaac(args, cell, policy, plan)
    finally:
        for sink in sinks:
            sink.close()


if __name__ == "__main__":
    raise SystemExit(main())
