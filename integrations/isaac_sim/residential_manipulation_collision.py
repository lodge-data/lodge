"""Author inspectable collision panels for manipulation inside the refrigerator."""

from __future__ import annotations

from typing import Any

try:
    from .collision_replacement import (
        mark_collision_replacement,
        mark_pre_actuation_occlusion,
        suspend_rigid_body_during_collision_replacement,
    )
    from .residential_scene_spec import REFRIGERATOR_SHELF_CENTER_Z_M
except ImportError:
    from collision_replacement import (
        mark_collision_replacement,
        mark_pre_actuation_occlusion,
        suspend_rigid_body_during_collision_replacement,
    )
    from residential_scene_spec import REFRIGERATOR_SHELF_CENTER_Z_M


def configure_refrigerator_manipulation_collision(
    stage: Any,
    refrigerator_record: dict[str, Any],
    *,
    excluded_body_paths: list[str],
) -> dict[str, Any]:
    """Replace the sealed cabinet-body collider while preserving its articulated doors."""

    from pxr import Gf, Usd, UsdGeom, UsdPhysics

    body_path = refrigerator_record.get("observation_prim_path")
    if not isinstance(body_path, str):
        raise RuntimeError("refrigerator has no observation body for collision decomposition")
    body = stage.GetPrimAtPath(body_path)
    if not body.IsValid():
        raise RuntimeError("refrigerator observation body is unavailable")
    body_was_instance = body.IsInstance()
    if body_was_instance and not body.SetInstanceable(False):
        raise RuntimeError("could not de-instance the sealed refrigerator cabinet body")

    root = f"{body_path}/ManipulationCollision"
    removed_colliders = []
    prefix = f"{body_path}/"
    for prim in stage.Traverse():
        prim_path = str(prim.GetPath())
        if (prim_path == body_path or prim_path.startswith(prefix)) and prim.HasAPI(
            UsdPhysics.CollisionAPI
        ):
            mark_collision_replacement(prim, root)
            removed_colliders.append(prim_path)
    if not removed_colliders:
        raise RuntimeError("refrigerator observation body had no sealed collider to decompose")
    for excluded_body_path in excluded_body_paths:
        excluded_body = stage.GetPrimAtPath(excluded_body_path)
        if not excluded_body.IsValid():
            raise RuntimeError(f"excluded refrigerator body is missing: {excluded_body_path}")
        suspend_rigid_body_during_collision_replacement(excluded_body)

    drawer_joint = next(
        (
            stage.GetPrimAtPath(record["prim_path"])
            for record in refrigerator_record.get("joints", [])
            if record.get("type") == "PhysicsFixedJoint"
            and "glass_drawer" in str(record.get("prim_path"))
        ),
        None,
    )
    drawer_targets = (
        drawer_joint.GetRelationship("physics:body1").GetTargets()
        if drawer_joint is not None and drawer_joint.IsValid()
        else []
    )
    if len(drawer_targets) != 1:
        raise RuntimeError("refrigerator glass drawer has no unique fixed body")
    drawer_body = stage.GetPrimAtPath(drawer_targets[0])
    drawer_instance = drawer_body
    while drawer_instance.IsValid() and not drawer_instance.IsInstance():
        drawer_instance = drawer_instance.GetParent()
    if not drawer_instance.IsValid() or not drawer_instance.SetInstanceable(False):
        raise RuntimeError("could not de-instance the refrigerator glass drawer")
    drawer_body = stage.GetPrimAtPath(drawer_targets[0])
    if not drawer_body.HasAPI(UsdPhysics.CollisionAPI):
        raise RuntimeError("refrigerator glass drawer has no replaceable collider")
    mark_collision_replacement(drawer_body, root)
    removed_colliders.append(str(drawer_body.GetPath()))

    panel_specs = {
        "Back": ((0.0, 0.42, 0.865), (0.68, 0.04, 1.65)),
        "Left": ((-0.34, 0.08, 0.865), (0.04, 0.64, 1.65)),
        "Right": ((0.34, 0.08, 0.865), (0.04, 0.64, 1.65)),
        "Top": ((0.0, 0.08, 1.69), (0.68, 0.64, 0.04)),
        "Bottom": ((0.0, 0.08, 0.04), (0.68, 0.64, 0.04)),
        "Shelf": ((0.0, 0.06, REFRIGERATOR_SHELF_CENTER_Z_M), (0.64, 0.68, 0.03)),
        "DrawerBottom": ((0.0, 0.2, 0.21), (0.42, 0.42, 0.03)),
        "DrawerBack": ((0.0, 0.4, 0.46), (0.42, 0.03, 0.5)),
        "DrawerLeft": ((-0.21, 0.2, 0.46), (0.03, 0.42, 0.5)),
        "DrawerRight": ((0.21, 0.2, 0.46), (0.03, 0.42, 0.5)),
        "DrawerFront": ((0.0, -0.01, 0.46), (0.42, 0.03, 0.5)),
    }
    panel_paths = []
    UsdGeom.Scope.Define(stage, root)
    for name, (position, dimensions) in panel_specs.items():
        path = f"{root}/{name}"
        cube = UsdGeom.Cube.Define(stage, path)
        cube.CreateSizeAttr(1.0)
        cube.AddTranslateOp().Set(Gf.Vec3d(*position))
        cube.AddScaleOp().Set(Gf.Vec3d(*dimensions))
        cube.CreatePurposeAttr().Set(UsdGeom.Tokens.proxy)
        UsdPhysics.CollisionAPI.Apply(cube.GetPrim())
        panel_paths.append(path)

    driven_door_joint = next(
        (
            stage.GetPrimAtPath(record["prim_path"])
            for record in refrigerator_record.get("joints", [])
            if record.get("type") == "PhysicsRevoluteJoint"
            and float(record.get("upper_limit", 0.0)) > 0.0
        ),
        None,
    )
    if driven_door_joint is None or not driven_door_joint.IsValid():
        raise RuntimeError("refrigerator has no positive-limit door joint")
    door_targets = driven_door_joint.GetRelationship("physics:body1").GetTargets()
    if len(door_targets) != 1:
        raise RuntimeError("refrigerator door joint has no unique driven body")
    door_body = stage.GetPrimAtPath(door_targets[0])
    if not door_body.IsValid():
        raise RuntimeError("refrigerator driven door body is missing")
    occlusion_joint = next(
        (
            stage.GetPrimAtPath(record["prim_path"])
            for record in refrigerator_record.get("joints", [])
            if record.get("type") == "PhysicsRevoluteJoint"
            and float(record.get("lower_limit", 0.0)) < 0.0
        ),
        None,
    )
    occlusion_targets = (
        occlusion_joint.GetRelationship("physics:body1").GetTargets()
        if occlusion_joint is not None and occlusion_joint.IsValid()
        else []
    )
    if len(occlusion_targets) != 1:
        raise RuntimeError("refrigerator occlusion door has no unique driven body")
    occlusion_body = stage.GetPrimAtPath(occlusion_targets[0])
    door_instance = occlusion_body
    while door_instance.IsValid() and not door_instance.IsInstance():
        door_instance = door_instance.GetParent()
    if not door_instance.IsValid() or not door_instance.SetInstanceable(False):
        raise RuntimeError("could not de-instance the refrigerator occlusion door")
    occlusion_body = stage.GetPrimAtPath(occlusion_targets[0])
    door_proxy_path = f"{occlusion_body.GetPath()}/ManipulationCollision/DoorPanel"
    door_proxy = UsdGeom.Cube.Define(stage, door_proxy_path)
    door_proxy.CreateSizeAttr(1.0)
    door_proxy.AddTranslateOp().Set(Gf.Vec3d(-0.17, 0.0, 0.02))
    door_proxy.AddScaleOp().Set(Gf.Vec3d(0.34, 0.04, 1.65))
    door_proxy.CreatePurposeAttr().Set(UsdGeom.Tokens.proxy)
    UsdPhysics.CollisionAPI.Apply(door_proxy.GetPrim())
    mark_pre_actuation_occlusion(door_proxy.GetPrim())

    shelf = UsdGeom.Cube(stage.GetPrimAtPath(f"{root}/Shelf"))
    shelf_top_m = float(
        shelf.ComputeWorldBound(Usd.TimeCode.Default(), UsdGeom.Tokens.proxy)
        .ComputeAlignedBox()
        .GetMax()[2]
    )

    closed_joint_drives = []
    for joint_record in refrigerator_record.get("joints", []):
        joint_path = joint_record.get("prim_path")
        joint_type = joint_record.get("type")
        if not isinstance(joint_path, str) or joint_type not in {
            "PhysicsPrismaticJoint",
            "PhysicsRevoluteJoint",
        }:
            continue
        joint = stage.GetPrimAtPath(joint_path)
        drive_name = "angular" if joint_type == "PhysicsRevoluteJoint" else "linear"
        drive = UsdPhysics.DriveAPI.Apply(joint, drive_name)
        drive.CreateTypeAttr("force")
        drive.CreateTargetPositionAttr(0.0)
        drive.CreateStiffnessAttr(10_000.0)
        drive.CreateDampingAttr(1_000.0)
        drive.CreateMaxForceAttr(10_000.0)
        closed_joint_drives.append(joint_path)

    return {
        "kind": "articulated_open_panel_shell_v1",
        "rigid_body_prim_path": body_path,
        "deinstanced_cabinet_body": body_was_instance,
        "disabled_sealed_collider_paths": removed_colliders,
        "activation_mode": "disable_after_physics_init_v1",
        "suspended_rigid_body_prim_paths": excluded_body_paths,
        "panel_prim_paths": panel_paths,
        "driven_door_body_prim_path": str(door_body.GetPath()),
        "door_proxy_prim_path": door_proxy_path,
        "door_proxy_mode": "pre_actuation_occlusion_v1",
        "shelf_top_m": shelf_top_m,
        "closed_joint_drive_prim_paths": closed_joint_drives,
    }


__all__ = ["configure_refrigerator_manipulation_collision"]
