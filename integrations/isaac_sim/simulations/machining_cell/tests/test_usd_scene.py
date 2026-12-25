"""The Isaac-side scene code, run against real pxr with synthetic assets (no Isaac Sim needed).

Skipped when usd-core is not installed:
    uv run --no-project --with pytest --with pillow --with usd-core --with numpy \
        python -m pytest tests/test_usd_scene.py
"""

from __future__ import annotations

import math

import pytest

pytest.importorskip("pxr")

import usd_fakes  # noqa: E402
from pxr import Gf, Usd, UsdGeom, UsdShade  # noqa: E402

usd_fakes.stub_omni_client()

import dims  # noqa: E402
from cell_helpers import make_cell  # noqa: E402
from cellsim import WorkOrder  # noqa: E402
from cellsim.demo import demo_cell  # noqa: E402
from scene import layout, usd_build  # noqa: E402
from scene import robot as robot_module  # noqa: E402
from scene.apply import SceneApplier  # noqa: E402
from scene.evidence import Evidence  # noqa: E402
from scene.state import SceneModel  # noqa: E402


@pytest.fixture
def world(tmp_path):
    assets = usd_fakes.write_assets(tmp_path / "assets")
    stage = Usd.Stage.CreateInMemory()
    kit = usd_fakes.FakeKit(stage)
    handles = usd_build.build_stage(stage, kit, assets)
    robot_module.resolve_robot_url = lambda root: str(assets / "usd" / "ur10e.usd")
    return stage, handles, assets


def test_stage_has_every_machine_with_its_pivots_lamps_and_screen(world):
    stage, handles, _ = world
    assert set(handles.machines) == set(layout.MACHINES)
    vmc = handles.machines["VMC1"]
    assert set(vmc.rigs) == {"Door_L", "Door_R", "Head", "Table"}
    assert set(vmc.lamps) == set("GARB") and vmc.screen is not None
    assert stage.GetPrimAtPath("/World/Furniture/RACK_RAW").IsValid()
    assert stage.GetPrimAtPath("/World/Lights/Work_VMC1").IsValid()


def test_missing_asset_fails_loudly(tmp_path):
    stage = Usd.Stage.CreateInMemory()
    with pytest.raises(FileNotFoundError, match="build_all.sh"):
        usd_build.build_stage(stage, usd_fakes.FakeKit(stage), tmp_path)


def test_rig_rotates_about_its_own_origin_and_slides_along_parent_axes(world):
    _, handles, _ = world
    from scene.usd_util import rotate, translate

    rig = handles.machines["VMC1"].rigs["Table"]
    rig.set(rotate("z", 90.0))
    turned = rig.readback().TransformDir(Gf.Vec3d(1, 0, 0))
    assert abs(turned[1] - 1.0) < 1e-9 and abs(turned[0]) < 1e-9
    rig.set(translate(0.3, 0, 0))
    assert abs(rig.readback().ExtractTranslation()[0] - 0.3) < 1e-9


def test_robot_rig_matches_the_authored_links_and_reaches_its_ready_pose(world):
    _, handles, _ = world
    rig = robot_module.RobotRig(handles, "unused")
    assert rig.zero_pose_error_m < 1e-6
    bx, by = layout.ROBOT_BASE_XY
    tcp = rig.tcp_world(rig.q)
    assert math.dist(tcp, (bx, by + 0.42, layout.PEDESTAL_HEIGHT + 0.55)) < 0.005
    # the gripper axis really points down at the ready pose
    tool = rig.chain.fk(rig.q).TransformDir(rig.tool_dir).GetNormalized()
    assert tool[2] < -0.99


def test_authored_link_poses_equal_forward_kinematics_after_moving(world):
    _, handles, _ = world
    rig = robot_module.RobotRig(handles, "unused")
    q = [20.0, -80.0, 95.0, -105.0, -85.0, 30.0]
    rig.apply(q, 0.5)
    for link, expected in zip(rig.link_prims, rig.link_worlds(q)):
        actual = UsdGeom.Xformable(link).ComputeLocalToWorldTransform(Usd.TimeCode.Default())
        assert (actual.ExtractTranslation() - expected.ExtractTranslation()).GetLength() < 1e-6
    gripper = (
        rig.link_prims[-1]
        .GetStage()
        .GetPrimAtPath(rig.link_prims[-1].GetPath().AppendChild("Gripper").AppendChild("FingerL"))
    )
    tip = UsdGeom.Xformable(gripper).ComputeLocalToWorldTransform(Usd.TimeCode.Default())
    assert abs(tip.ExtractTranslation()[2] - rig.tcp_world(q)[2]) < 0.05


def drive(scene_model, cell, until, step=1.0):
    seen = len(cell.log)
    while cell.now < until:
        cell.run_until(cell.now + step)
        for ev in cell.log[seen:]:
            scene_model.apply(ev)
        seen = len(cell.log)


def test_cobot_job_is_planned_to_the_slots_and_the_part_follows_the_gripper(world):
    _, handles, _ = world
    rig = robot_module.RobotRig(handles, "unused")
    cell = make_cell([WorkOrder("WO-1", "manifold", 4, due_s=86400.0)], cycle_scale=0.25)
    scene_model = SceneModel()
    scene_model.on_job = rig.plan
    drive(scene_model, cell, 2500.0)
    job = next(j for j in scene_model.jobs.values() if j.kind == "load" and j.plan is not None)
    traj = job.plan
    # the gripper reaches the part at the tray, closes, and lets go at the machine slot
    grasp = next(s for s in traj.samples if s.gripper >= 0.99 and s.holding)
    assert math.dist(grasp.tcp[:2], job.src[:2]) < 0.01
    release = [s for s in traj.samples if s.holding][-1]
    assert math.dist(release.tcp[:2], job.dst[:2]) < 0.02
    for before, after in zip(traj.samples, traj.samples[1:]):  # no joint leaps between samples
        assert max(abs(a - b) for a, b in zip(before.q, after.q)) < 60.0
    assert max(s.p for s in traj.samples) == 1.0 and traj.samples[0].p == 0.0


def test_applier_drives_doors_lamps_screens_and_parts_from_the_event_stream(world, tmp_path):
    stage, handles, _ = world
    rig = robot_module.RobotRig(handles, "unused")
    cell, policy, plan = demo_cell(32)
    scene_model = SceneModel()
    evidence = Evidence(tmp_path / "evidence.jsonl")
    applier = SceneApplier(handles, rig, None, evidence)
    scene_model.on_job = rig.plan
    t = 0.0
    seen = 0
    frames = 0
    while t < plan.window_start_s + 400.0:
        t = min(t + 15.0, plan.window_start_s + 400.0)
        cell.run_until(t)
        policy.step()
        for ev in cell.log[seen:]:
            scene_model.apply(ev)
        seen = len(cell.log)
        if t > plan.window_start_s:
            scene_model.set_on_shift(cell.operators_on_shift())
            state = scene_model.frame(t, 1 / 30, rig)
            applier.apply(state, scene_model.video_t, 1 / 30)
            evidence.check_agreement(t, state)
            frames += 1
    assert frames > 10
    # lamps follow state: VMC1 is cutting -> green lens carries the lit material
    vmc1 = handles.machines["VMC1"]
    look = state.machines["VMC1"]
    bound = UsdShade.MaterialBindingAPI(vmc1.lamps["G"]).ComputeBoundMaterial()[0]
    assert look.state == "RUN" and bound and bound.GetPath().name == "LampOn_G"
    # parts exist as prims with transforms, above the floor
    parts = [stage.GetPrimAtPath(p) for p in ("/World/Parts",)]
    assert parts[0].GetChildren()
    for child in parts[0].GetChildren():
        if UsdGeom.Imageable(child).ComputeVisibility() == UsdGeom.Tokens.inherited:
            xf = UsdGeom.Xformable(child).ComputeLocalToWorldTransform(Usd.TimeCode.Default())
            assert xf.ExtractTranslation()[2] > -0.01
    summary = evidence.close({})
    assert summary["mismatches"] == 0 and summary["checks"] > 0


def test_door_prim_follows_the_model_state(world):
    stage, handles, _ = world
    cell = make_cell([WorkOrder("WO-1", "shaft", 3, due_s=86400.0)], cycle_scale=0.25)
    scene_model = SceneModel()
    applier = SceneApplier(handles, None, None, Evidence(None))
    states = {}
    seen = 0
    while cell.now < 1200.0:
        cell.run_until(cell.now + 5.0)
        for ev in cell.log[seen:]:
            scene_model.apply(ev)
        seen = len(cell.log)
        state = scene_model.frame(cell.now, 1 / 30, None)
        applier.apply(state, scene_model.video_t, 1 / 30)
        look = state.machines["LATHE1"]
        door = handles.machines["LATHE1"].rigs["Door_R"].readback().ExtractTranslation()[0]
        states[(look.state, look.reason)] = door
    assert states[("RUN", "cycle")] < 0.01
    assert states[("SETUP", "changeover")] > dims.LATHE_DOOR_TRAVEL * 0.99
