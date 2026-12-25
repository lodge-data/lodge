"""Operators: NVIDIA characters animated with retargeted NVIDIA clips (plant-twin retarget.py).

Each frame the retargeted joint poses of the current clip are written to the character's
SkelAnimation. Walking speed matches the clip's stride so feet do not slide.
"""

from __future__ import annotations

import math

from pxr import Gf, Sdf, Usd, UsdGeom, UsdSkel, Vt

from scene import layout
from scene.state import WALK_SPEED, OperatorVisual

FOLDERS = {
    "OP-A": "male_adult_construction_01_new",
    "OP-B": "female_adult_police_03_new",
    "OP-C": "male_adult_construction_03",
}
CLIPS = {"idle": "stand_idle_loop", "walk": "stand_walk_loop_in_place", "work": "stand_idle_loop"}


class Person:
    def __init__(self, handles, assets_root: str, op_id: str, folder: str):
        self.id = op_id
        stage = handles.stage
        x, y, heading = layout.OPERATOR_HOME[op_id]
        self.path = f"/World/People/{op_id.replace('-', '_')}"
        handles.kit.ref(
            self.path,
            f"{assets_root}/Isaac/People/Characters/{folder}/{folder}.usd",
            (x, y, 0.0),
            heading,
        )
        self.prim = stage.GetPrimAtPath(self.path)
        ops = {op.GetOpName(): op for op in UsdGeom.Xformable(self.prim).GetOrderedXformOps()}
        self.op_t, self.op_rz = ops["xformOp:translate"], ops["xformOp:rotateZ"]
        self.skel = next((p for p in Usd.PrimRange(self.prim) if p.IsA(UsdSkel.Skeleton)), None)
        if self.skel is None:
            raise RuntimeError(f"no skeleton under {self.path}")
        self.anim = UsdSkel.Animation.Define(stage, f"{self.path}/AnimClip")
        self.retargeters: dict[str, tuple] = {}
        self.visible: bool | None = None

    def _clip(self, mode: str, clips: dict):
        if mode not in self.retargeters:
            clip = clips[mode]
            from retarget import Retargeter

            rt = Retargeter(self.skel, clip, heading_only=True)
            fwd = Gf.Vec3d(rt.b_frame[1][0], rt.b_frame[1][1], rt.b_frame[1][2])
            yaw = math.degrees(math.atan2(fwd[1], fwd[0]))
            poses = [rt.pose(k) for k in range(len(clip.frames))]
            stride = clip.stride_speed(rt.scale) if mode == "walk" else 0.0
            self.retargeters[mode] = (rt, poses, yaw, stride)
            if mode == "idle":
                self.anim.CreateJointsAttr().Set(Vt.TokenArray(rt.joints))
                self.anim.CreateScalesAttr().Set(
                    Vt.Vec3hArray([Gf.Vec3h(1, 1, 1)] * len(rt.joints))
                )
                UsdSkel.BindingAPI.Apply(self.skel).CreateAnimationSourceRel().SetTargets(
                    [Sdf.Path(self.anim.GetPath())]
                )
        return self.retargeters[mode]


class PeopleRig:
    def __init__(self, handles, assets_root: str):
        from retarget import Clip  # plant-twin; its directory is on sys.path once usd_build loads

        self.clips = {
            mode: Clip(f"{assets_root}/Isaac/People/Animations/{name}.skelanim.usd")
            for mode, name in CLIPS.items()
        }
        self.people = {
            op: Person(handles, assets_root, op, folder) for op, folder in FOLDERS.items()
        }
        for person in self.people.values():  # build idle first: it binds the animation source
            person._clip("idle", self.clips)
        walk = next(iter(self.people.values()))._clip("walk", self.clips)
        self.walk_scale = WALK_SPEED / max(walk[3], 0.1)

    def apply(self, ops: dict[str, OperatorVisual], video_t: float) -> None:
        for op_id, vis in ops.items():
            person = self.people[op_id]
            if person.visible != vis.visible:
                img = UsdGeom.Imageable(person.prim)
                img.MakeVisible() if vis.visible else img.MakeInvisible()
                person.visible = vis.visible
            if not vis.visible:
                continue
            rt, poses, yaw, _ = person._clip(vis.mode, self.clips)
            person.op_t.Set(Gf.Vec3d(vis.x, vis.y, 0.0))
            person.op_rz.Set(float(vis.heading - yaw))
            rate = self.walk_scale if vis.mode == "walk" else 1.0
            phase = sum(ord(c) for c in op_id) * 7
            frame = (int(video_t * self.clips[vis.mode].tcps * rate) + phase) % len(poses)
            t_list, r_list = poses[frame]
            person.anim.GetTranslationsAttr().Set(Vt.Vec3fArray(t_list))
            person.anim.GetRotationsAttr().Set(Vt.QuatfArray(r_list))
