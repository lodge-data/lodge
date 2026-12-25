"""Write a FrameState into the USD stage: doors, spindles, probes, lamps, screens, parts, people.

Isaac only. Reads state back from the stage for the evidence log, so the file proves the stage took
the command rather than just that we issued it.
"""

from __future__ import annotations

import math
import re

from pxr import Gf, Usd, UsdGeom, UsdShade

import dims
from scene import layout
from scene.evidence import Evidence
from scene.state import FrameState
from scene.usd_build import WORK_LIGHT, WORK_LOW, Handles, MachineHandle
from scene.usd_util import matrix_trs, rotate, sin01, smoothstep, translate

READBACK_EVERY = 45  # frames
PART_PATH = re.compile(r"[^A-Za-z0-9_]")


class UnitPrim:
    def __init__(self, stage: Usd.Stage, assets, uid: str, family: str):
        self.path = f"/World/Parts/{PART_PATH.sub('_', uid)}"
        self.family = family
        xf = UsdGeom.Xform.Define(stage, self.path)
        self.op = xf.AddTransformOp()
        self.children: dict[bool, Usd.Prim] = {}
        self.stage, self.assets = stage, assets
        self.visible: bool | None = None
        self.shown: bool | None = None
        self.last = None

    def child(self, machined: bool) -> Usd.Prim:
        if machined not in self.children:
            name = f"part_{self.family}_{'machined' if machined else 'blank'}"
            prim = self.stage.DefinePrim(
                f"{self.path}/{'machined' if machined else 'blank'}", "Xform"
            )
            prim.GetReferences().AddReference(str(self.assets / "usd" / f"{name}_isaac.usd"))
            self.children[machined] = prim
        return self.children[machined]


class SceneApplier:
    def __init__(self, handles: Handles, robot, people, evidence: Evidence):
        self.h, self.robot, self.people, self.ev = handles, robot, people, evidence
        UsdGeom.Xform.Define(handles.stage, "/World/Parts")
        self.units: dict[str, UnitPrim] = {}
        self.smooth: dict[str, dict[str, float]] = {}
        self.frame_no = 0

    # ------------------------------------------------------------------ per frame

    def apply(self, frame: FrameState, video_t: float, dt: float) -> None:
        self.frame_no += 1
        for mid, mh in self.h.machines.items():
            self._machine(mh, frame, dt)
        self._units(frame)
        if self.people is not None:
            self.people.apply(frame.operators, video_t)
        if self.frame_no % READBACK_EVERY == 0:
            self._readback(frame)

    # ------------------------------------------------------------------ machines

    def _ease(self, mid: str, key: str, target: float, dt: float, rate: float = 4.0) -> float:
        cur = self.smooth.setdefault(mid, {}).get(key, target)
        cur += (target - cur) * min(1.0, dt * rate)
        self.smooth[mid][key] = cur
        return cur

    def _machine(self, mh: MachineHandle, frame: FrameState, dt: float) -> None:
        look, motion = frame.machines[mh.id], frame.machine_motion[mh.id]
        rigs, side = mh.rigs, mh.sidecar
        a, ph = motion["active"], motion["phase"]
        if "Door_L" in rigs:
            travel = side["door_travel"] * look.door
            rigs["Door_L"].set(translate(-travel, 0, 0))
            rigs["Door_R"].set(translate(travel, 0, 0))
        if mh.asset.startswith("vmc"):
            rigs["Head"].set(translate(0, 0, -side["head_travel"] * a * sin01(ph * 0.9)))
            if side["table_motion"] == "rotate_c":
                rigs["Table"].set(rotate("z", motion["table_deg"]))
            else:
                rigs["Table"].set(translate(0.15 * a * math.sin(ph * 0.4), 0, 0))
        elif mh.asset == "lathe":
            rigs["Chuck"].set(rotate("x", (ph * 120.0) % 360.0 * (1.0 if a > 0.02 else 0.0)))
            rigs["Carriage"].set(translate(-side["carriage_travel"] * a * sin01(ph * 0.5), 0, 0))
            rigs["Turret"].set(rotate("x", 45.0 * int(ph / 5.0)))
        elif mh.asset == "cmm":
            rigs["Bridge"].set(translate(0, 0.09 * a * math.sin(ph * 0.8), 0))
            rigs["Carriage"].set(translate(0.09 * a * math.sin(ph * 1.3 + 1.0), 0, 0))
            rigs["Quill"].set(translate(0, 0, -0.05 * a * sin01(ph * 2.1)))
        elif mh.asset == "saw":
            target = side["head_drop_deg"] * smoothstep(motion["cycle_progress"] / 0.9)
            rigs["SawHead"].set(rotate("x", self._ease(mh.id, "saw", target, dt)))
        self._lamps(mh, look)
        self._screen(mh, look)

    def _lamps(self, mh: MachineHandle, look) -> None:
        lit = layout.stack_lamps(look.state, look.reason)
        key = tuple(sorted(lit.items()))
        if key == mh.lamp_state:
            return
        mh.lamp_state = key
        for lens, on in lit.items():
            prim = mh.lamps[lens]
            if on:
                self.h.kit.bind(prim, self.h.lamp_mats[(lens, True)])
            else:
                UsdShade.MaterialBindingAPI(prim).UnbindDirectBinding()
        want = layout.work_light_on(look.state, look.reason)
        if mh.light is not None and want != mh.light_state:
            mh.light.GetIntensityAttr().Set(WORK_LIGHT * self.h.light_scale if want else 0.0)
            mh.light2.GetIntensityAttr().Set(WORK_LOW * self.h.light_scale if want else 0.0)
            mh.light_state = want

    def _screen(self, mh: MachineHandle, look) -> None:
        if mh.screen is None:
            return
        kind = look.flash[0] if look.flash else layout.screen_kind(look.state, look.reason)
        if kind != mh.screen_state:
            self.h.kit.bind(mh.screen, self.h.screen_mats[kind])
            mh.screen_state = kind

    # ------------------------------------------------------------------ parts

    def _units(self, frame: FrameState) -> None:
        live = set()
        for uid, (pose, scale, visible, family, machined, location) in frame.units.items():
            up = self.units.get(uid)
            if up is None:
                up = self.units[uid] = UnitPrim(self.h.stage, self.h.assets, uid, family)
            show = visible and scale > 0.02
            live.add(uid)
            if show:
                matrix = self._part_matrix(pose, scale, family, location, frame)
                if matrix != up.last:
                    up.op.Set(matrix)
                    up.last = matrix
                self._variant(up, machined)
            self._visibility(up, show)
        for uid, up in self.units.items():
            if uid not in live:
                self._visibility(up, False)

    def _visibility(self, up: UnitPrim, show: bool) -> None:
        if up.visible == show:
            return
        up.visible = show
        img = UsdGeom.Imageable(self.h.stage.GetPrimAtPath(up.path))
        img.MakeVisible() if show else img.MakeInvisible()

    def _variant(self, up: UnitPrim, machined: bool) -> None:
        if up.shown == machined:
            return
        for flag, prim in up.children.items():
            if flag != machined:
                UsdGeom.Imageable(prim).MakeInvisible()
        UsdGeom.Imageable(up.child(machined)).MakeVisible()
        up.shown = machined

    def _part_matrix(self, pose, scale: float, family: str, location: str, frame: FrameState):
        x, y, z, yaw = pose
        if location == "VMC1":
            yaw += frame.machine_motion["VMC1"]["table_deg"]
        elif location == "VMC2":
            m = frame.machine_motion["VMC2"]
            x += 0.15 * m["active"] * math.sin(m["phase"] * 0.4)
        base = matrix_trs(x, y, z, yaw, scale)
        if location == "LATHE1":
            m = frame.machine_motion["LATHE1"]
            size = dims.PART_SIZE[family]
            centre = Gf.Vec3d(x, y, z + size[2] / 2)
            spin = rotate("x", (m["phase"] * 120.0) % 360.0 * (1.0 if m["active"] > 0.02 else 0.0))
            return base * translate(*(-centre)) * spin * translate(*centre)
        return base

    # ------------------------------------------------------------------ evidence

    def _readback(self, frame: FrameState) -> None:
        for mid, mh in self.h.machines.items():
            if "Door_R" not in mh.rigs:
                continue
            got = (
                mh.rigs["Door_R"].readback().ExtractTranslation()[0]
                - mh.rigs["Door_R"].base.ExtractTranslation()[0]
            )
            want = mh.sidecar["door_travel"] * frame.machines[mid].door
            self.ev.record(
                "readback",
                machine=mid,
                sim_t=round(frame.sim_now, 1),
                state=frame.machines[mid].state,
                door_x_m=round(got, 4),
                door_expected_m=round(want, 4),
                ok=abs(got - want) < 1e-3,
            )
        if self.robot is not None and frame.robot is not None:
            tcp = self.robot.tcp_world(self.robot.q)
            self.ev.record(
                "robot",
                sim_t=round(frame.sim_now, 1),
                tcp=[round(v, 4) for v in tcp],
                holding=frame.robot.holding,
                tcp_error_m=round(math.dist(tcp, frame.robot.tcp), 5),
            )
