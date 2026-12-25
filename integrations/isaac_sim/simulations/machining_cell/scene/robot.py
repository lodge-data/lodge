"""UR10e tending machine VMC1: kinematic rig, gripper, and pick-and-place trajectories. Isaac only.

The arm is posed by forward kinematics of its own joint definitions (no physics stepping), and each
cobot job from the factory model is planned with damped-least-squares IK (plant-twin ik.Chain).
The job's duration is the model's load or unload step, so the arm is exactly as fast as the plant.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import omni.client
from pxr import Gf, Usd, UsdGeom, UsdPhysics

import dims
from scene import layout
from scene.state import CobotJob, RobotPose
from scene.usd_util import SimpleMaterial, add_box

UR_CANDIDATES = (
    "Isaac/Robots/UniversalRobots/ur10e/ur10e.usd",
    "Isaac/Robots/UniversalRobots/ur10e/ur10e_instanceable.usd",
    "Isaac/Robots/UR10e/ur10e.usd",
)
JOINT_KEYS = ("shoulder_pan", "shoulder_lift", "elbow", "wrist_1", "wrist_2", "wrist_3")
FLANGE_LEN = 0.11655
GRIPPER_LEN = 0.17  # flange to finger tips
FINGER_HALF = 0.007
READY_Q = [0.0, -100.0, 110.0, -100.0, -90.0, 0.0]
DOWN = Gf.Vec3d(0, 0, -1)
CLEAR = 0.20  # approach height above a pick or place point
STEP = 0.06  # Cartesian sampling distance for IK waypoints
MAX_JOINT_JUMP = 60.0  # degrees between adjacent samples before the path is rejected
FALLBACK_SEEDS = [
    [p, lift, el, w1, w2, 0.0]
    for p in (0.0, 90.0, -90.0)
    for lift, el, w1, w2 in (
        (-100, 110, -100, -90),
        (-60, 60, -120, -90),
        (-120, 100, -70, 90),
        (-90, 90, -90, -90),
    )
]


@dataclass
class Sample:
    p: float
    q: list[float]
    tcp: tuple[float, float, float]
    gripper: float
    holding: bool


class Trajectory:
    def __init__(self, samples: list[Sample]):
        self.samples = samples

    def at(self, p: float) -> Sample:
        s = self.samples
        if p <= s[0].p:
            return s[0]
        if p >= s[-1].p:
            return s[-1]
        lo, hi = 0, len(s) - 1
        while hi - lo > 1:
            mid = (lo + hi) // 2
            lo, hi = (mid, hi) if s[mid].p <= p else (lo, mid)
        u = (p - s[lo].p) / max(s[hi].p - s[lo].p, 1e-9)
        q = [a + (b - a) * u for a, b in zip(s[lo].q, s[hi].q)]
        tcp = tuple(a + (b - a) * u for a, b in zip(s[lo].tcp, s[hi].tcp))
        grip = s[lo].gripper + (s[hi].gripper - s[lo].gripper) * u
        return Sample(p, q, tcp, grip, s[lo].holding and s[hi].holding or s[lo].holding)


def resolve_robot_url(root: str) -> str:
    tried = []
    for rel in UR_CANDIDATES:
        url = f"{root}/{rel}"
        result, _ = omni.client.stat(url)
        if result == omni.client.Result.OK:
            return url
        tried.append(url)
    raise FileNotFoundError(f"no UR10e asset found; tried {tried}")


class RobotRig:
    def __init__(self, handles, assets_root: str):
        self.h = handles
        stage = handles.stage
        bx, by = layout.ROBOT_BASE_XY
        url = resolve_robot_url(assets_root)
        handles.kit.ref("/World/Robot", url, (bx, by, layout.PEDESTAL_HEIGHT), 90.0)
        self.root = stage.GetPrimAtPath("/World/Robot")
        self.base_xyz = (bx, by, layout.PEDESTAL_HEIGHT)
        self._find_joints(stage)
        from ik import Chain  # plant-twin; its directory is on sys.path once usd_build is imported

        self.chain = Chain(stage, self.joint_prims, self.base_world)
        self._check_zero_pose()
        self.link_ops = [self._link_op(p) for p in self.link_prims]
        self._find_tool()
        self.grip_half = 0.06
        self._build_gripper(stage)
        self.q = self._ik(READY_Q, (bx, by + 0.42, layout.PEDESTAL_HEIGHT + 0.55))
        self.plan_q = list(self.q)  # where the last planned job ends: the next one starts here
        self.apply(self.q, 0.0)

    # ------------------------------------------------------------------ discovery

    def _find_joints(self, stage: Usd.Stage) -> None:
        joints = [p for p in Usd.PrimRange(self.root) if p.IsA(UsdPhysics.RevoluteJoint)]
        by_key = {}
        for key in JOINT_KEYS:
            hits = [p for p in joints if key in p.GetName()]
            if len(hits) != 1:
                raise RuntimeError(
                    f"expected one joint named *{key}*, found "
                    f"{[p.GetPath().pathString for p in hits]} of "
                    f"{[p.GetName() for p in joints]}"
                )
            by_key[key] = hits[0]
        self.joint_prims = [by_key[k] for k in JOINT_KEYS]
        self.link_prims = []
        for joint in self.joint_prims:
            targets = UsdPhysics.Joint(joint).GetBody1Rel().GetTargets()
            self.link_prims.append(stage.GetPrimAtPath(targets[0]))
        first_body = UsdPhysics.Joint(self.joint_prims[0]).GetBody0Rel().GetTargets()[0]
        base = stage.GetPrimAtPath(first_body)
        self.base_world = UsdGeom.Xformable(base).ComputeLocalToWorldTransform(
            Usd.TimeCode.Default()
        )

    def _check_zero_pose(self) -> None:
        """FK at q = 0 must reproduce where the asset authored its links, or the model of the
        joints is wrong and every pose after it would be too."""
        worst = 0.0
        for q0, link in zip(self.link_worlds([0.0] * 6), self.link_prims):
            actual = UsdGeom.Xformable(link).ComputeLocalToWorldTransform(Usd.TimeCode.Default())
            worst = max(worst, (actual.ExtractTranslation() - q0.ExtractTranslation()).GetLength())
        self.zero_pose_error_m = worst
        if worst > 0.002:
            raise RuntimeError(f"joint model disagrees with authored links by {worst:.4f} m")

    def _link_op(self, prim: Usd.Prim):
        xf = UsdGeom.Xformable(prim)
        xf.ClearXformOpOrder()
        op = xf.AddTransformOp()
        parent = UsdGeom.Xformable(prim.GetParent())
        return op, parent.ComputeLocalToWorldTransform(Usd.TimeCode.Default())

    def _find_tool(self) -> None:
        j6 = self.chain.joints[-1]
        frame1 = j6["L1inv"].GetInverse()
        axis = frame1.TransformDir(j6["axis"]).GetNormalized()
        prev_origin = self.link_worlds(READY_Q)[-2].ExtractTranslation()
        best = None
        for sign in (1.0, -1.0):
            d = axis * sign
            tip = self.chain.fk(READY_Q).Transform(d * (FLANGE_LEN + GRIPPER_LEN))
            dist = (tip - prev_origin).GetLength()
            best = max(best or (dist, d), (dist, d), key=lambda t: t[0])
        self.tool_dir = best[1]
        self.tcp = self.tool_dir * (FLANGE_LEN + GRIPPER_LEN)

    # ------------------------------------------------------------------ kinematics

    def link_worlds(self, q_deg) -> list[Gf.Matrix4d]:
        w, out = self.base_world, []
        for joint, q in zip(self.chain.joints, q_deg):
            rot = Gf.Matrix4d().SetRotate(Gf.Rotation(joint["axis"], q))
            w = joint["L1inv"] * rot * joint["L0"] * w
            out.append(w)
        return out

    def _solve(self, seed, target, iters: int = 160) -> tuple[list[float], float, float]:
        """Levenberg-Marquardt on tool position and tool axis direction (axis must point down).
        Returns (q in degrees, position error m, axis error degrees)."""
        goal_p, goal_d, w_dir = np.array(target, float), np.array([0.0, 0.0, -1.0]), 0.3
        q = np.array(seed, float)

        def residual(qv):
            p, d = self.chain.tool(qv, self.tcp, self.tool_dir)
            return np.concatenate([goal_p - p, w_dir * (goal_d - d)]), d

        err, axis = residual(q)
        lam = 1e-2
        for _ in range(iters):
            if np.linalg.norm(err[:3]) < 3e-4 and np.linalg.norm(err[3:]) / w_dir < 5e-3:
                break
            jac = np.zeros((6, 6))
            for k in range(6):
                dq = q.copy()
                dq[k] += 0.25
                jac[:, k] = (residual(dq)[0] - err) / -0.25
            improved = False
            for _ in range(10):
                step = jac.T @ np.linalg.solve(jac @ jac.T + lam * np.eye(6), err)
                trial = q + np.clip(step, -12.0, 12.0)
                trial_err, trial_axis = residual(trial)
                if trial_err @ trial_err < err @ err:
                    q, err, axis, lam, improved = (
                        trial,
                        trial_err,
                        trial_axis,
                        max(lam / 3, 1e-7),
                        True,
                    )
                    break
                lam *= 4
            if not improved:
                break
        angle = math.degrees(math.acos(max(-1.0, min(1.0, float(axis @ goal_d)))))
        return [float(v) for v in q], float(np.linalg.norm(err[:3])), angle

    def _ik(self, seed, target) -> list[float]:
        """Warm-started IK; falls back to a fixed set of arm configurations when it stalls."""
        tried = [list(seed), *FALLBACK_SEEDS]
        best = None
        for start in tried:
            q, pos_err, ang_err = self._solve(start, target)
            if pos_err < 0.003 and ang_err < 3.0:
                return q
            if best is None or pos_err + ang_err * 0.002 < best[0]:
                best = (pos_err + ang_err * 0.002, pos_err, ang_err)
        raise RuntimeError(
            f"IK failed for {tuple(round(v, 3) for v in target)}: "
            f"{best[1] * 1000:.1f} mm, {best[2]:.1f} deg after {len(tried)} starts"
        )

    def tcp_world(self, q) -> tuple[float, float, float]:
        p = self.chain.fk(q).Transform(self.tcp)
        return (p[0], p[1], p[2])

    def apply(self, q, gripper: float) -> None:
        for (op, parent_world), world in zip(self.link_ops, self.link_worlds(q)):
            op.Set(world * parent_world.GetInverse())
        self.q = list(q)
        closed, opened = self.grip_half + FINGER_HALF, self.grip_half + 0.035
        spread = opened + (closed - opened) * gripper
        self.finger_l.Set(Gf.Vec3d(-spread, 0, 0))
        self.finger_r.Set(Gf.Vec3d(spread, 0, 0))

    def _build_gripper(self, stage: Usd.Stage) -> None:
        """Parallel gripper on the last link: Z of the gripper frame runs along the tool axis."""
        path = self.link_prims[-1].GetPath().AppendChild("Gripper")
        root = UsdGeom.Xform.Define(stage, path)
        z_axis = Gf.Vec3d(self.tool_dir)
        helper = Gf.Vec3d(1, 0, 0) if abs(z_axis[0]) < 0.9 else Gf.Vec3d(0, 1, 0)
        x_axis = (helper - z_axis * Gf.Dot(helper, z_axis)).GetNormalized()
        y_axis = Gf.Cross(z_axis, x_axis)
        rows = (x_axis, y_axis, z_axis)
        frame = Gf.Matrix4d(
            *(c for r in rows for c in (r[0], r[1], r[2], 0)),
            0,
            0,
            0,
            1,
        )
        UsdGeom.Xformable(root).AddTransformOp().Set(frame)
        steel = SimpleMaterial(stage, "/World/Looks/GripSteel", (0.55, 0.57, 0.6), 0.35, 1.0)
        dark = SimpleMaterial(stage, "/World/Looks/GripDark", (0.05, 0.05, 0.06), 0.5, 0.3)
        add_box(stage, f"{path}/Adapter", (0, 0, FLANGE_LEN + 0.015), (0.09, 0.09, 0.03), dark)
        add_box(stage, f"{path}/Body", (0, 0, FLANGE_LEN + 0.075), (0.10, 0.07, 0.12), steel)
        z_fingers = FLANGE_LEN + GRIPPER_LEN - 0.035
        self.finger_l = self._finger(stage, f"{path}/FingerL", z_fingers, dark)
        self.finger_r = self._finger(stage, f"{path}/FingerR", z_fingers, dark)

    @staticmethod
    def _finger(stage: Usd.Stage, path: str, z: float, material) -> _TranslateHandle:
        add_box(stage, path, (0, 0, z), (2 * FINGER_HALF, 0.05, 0.07), material)
        return _TranslateHandle(stage.GetPrimAtPath(path), z)

    # ------------------------------------------------------------------ planning

    def plan(self, job: CobotJob) -> None:
        """Waypoints for one load or unload, as (progress, tcp, gripper, holding)."""
        lift = job.half_height
        src_tcp = (job.src[0], job.src[1], job.src[2] + lift)
        dst_tcp = (job.dst[0], job.dst[1], job.dst[2] + lift)
        front_y = layout.MACHINES[job.machine].y - dims.VMC_DEPTH / 2
        machine_pt = dst_tcp if job.kind == "load" else src_tcp
        tray_pt = src_tcp if job.kind == "load" else dst_tcp
        door_pt = (machine_pt[0], front_y + 0.10, machine_pt[2] + 0.30)
        cur = self.tcp_world(self.plan_q)

        def up(p):
            return (p[0], p[1], p[2] + CLEAR)

        if job.kind == "load":
            way = [
                (0.00, cur, 0.0, False),
                (0.08, door_pt, 0.0, False),
                (0.22, up(tray_pt), 0.0, False),
                (0.30, tray_pt, 0.0, False),
                (0.34, tray_pt, 1.0, True),
                (0.44, up(tray_pt), 1.0, True),
                (0.58, door_pt, 1.0, True),
                (0.70, up(machine_pt), 1.0, True),
                (0.78, machine_pt, 1.0, True),
                (0.82, machine_pt, 0.0, False),
                (0.88, up(machine_pt), 0.0, False),
                (0.95, door_pt, 0.0, False),
                (1.00, door_pt, 0.0, False),
            ]
        else:
            way = [
                (0.00, cur, 0.0, False),
                (0.12, up(machine_pt), 0.0, False),
                (0.24, machine_pt, 0.0, False),
                (0.28, machine_pt, 1.0, True),
                (0.38, up(machine_pt), 1.0, True),
                (0.52, door_pt, 1.0, True),
                (0.70, up(tray_pt), 1.0, True),
                (0.80, tray_pt, 1.0, True),
                (0.84, tray_pt, 0.0, False),
                (0.92, up(tray_pt), 0.0, False),
                (1.00, up(tray_pt), 0.0, False),
            ]
        job.plan = Trajectory(self._sample(way))

    def _sample(self, way) -> list[Sample]:
        q = list(self.plan_q)
        out: list[Sample] = []
        cur = self.tcp_world(q)
        # first leg: from wherever the arm is now to the first waypoint
        cur_p = way[0][0]
        out.append(Sample(cur_p, q, cur, way[0][2], way[0][3]))
        prev_tcp, prev = cur, way[0]
        for p, tcp, grip, holding in way:
            dist = math.dist(prev_tcp, tcp)
            if dist < 1e-6:
                out.append(Sample(p, q, tcp, grip, holding))
                prev_tcp, prev = tcp, (p, tcp, grip, holding)
                continue
            steps = max(1, int(math.ceil(dist / STEP)))
            for i in range(1, steps + 1):
                u = i / steps
                pt = tuple(a + (b - a) * u for a, b in zip(prev_tcp, tcp))
                qn = self._ik(q, pt)
                if max(abs(a - b) for a, b in zip(qn, q)) > MAX_JOINT_JUMP:
                    raise RuntimeError(
                        f"IK jump of {max(abs(a - b) for a, b in zip(qn, q)):.0f} deg"
                        f" near {tuple(round(v, 2) for v in pt)}"
                    )
                q = qn
                out.append(
                    Sample(
                        prev[0] + (p - prev[0]) * u,
                        q,
                        pt,
                        prev[2] + (grip - prev[2]) * u,
                        holding and prev[3],
                    )
                )
            prev_tcp, prev = tcp, (p, tcp, grip, holding)
        self.plan_q = list(q)
        return out

    # ------------------------------------------------------------------ RobotKinematics

    def pose(self, job: CobotJob, p: float) -> RobotPose:
        if job.plan is None:
            self.plan(job)
        self.grip_half = job.half_width
        s = job.plan.at(p)
        self.apply(s.q, s.gripper)
        return RobotPose(s.q, s.tcp, s.gripper, s.holding)


class _TranslateHandle:
    """Slides one finger sideways while keeping its height along the tool axis."""

    def __init__(self, prim: Usd.Prim, z: float):
        self.attr = prim.GetAttribute("xformOp:translate")
        self.z = z

    def Set(self, vec: Gf.Vec3d) -> None:  # noqa: N802 - mirrors the USD attribute call
        self.attr.Set(Gf.Vec3d(vec[0], vec[1], self.z))
