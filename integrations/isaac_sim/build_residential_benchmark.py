#!/usr/bin/env python3
"""Build and attest a physically decomposed residential scene in Isaac Sim."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:
    from .articulation_contract import layer_asset_dependencies
    from .bound_physics_stage import OBSERVATION_PRIM_RELATIONSHIP
    from .collision_replacement import arm_collision_replacements
    from .residential_capture import capture_views
    from .residential_manipulation_collision import configure_refrigerator_manipulation_collision
    from .residential_scene_spec import (
        ASSET_ROOT_SUFFIX,
        BENCHMARK_ID,
        ENTITY_SPECS,
        ROOM_SIZE_M,
        SURFACE_THICKNESS_M,
        EntitySpec,
    )
except ImportError:
    from articulation_contract import layer_asset_dependencies
    from bound_physics_stage import OBSERVATION_PRIM_RELATIONSHIP
    from collision_replacement import arm_collision_replacements
    from residential_capture import capture_views
    from residential_manipulation_collision import configure_refrigerator_manipulation_collision
    from residential_scene_spec import (
        ASSET_ROOT_SUFFIX,
        BENCHMARK_ID,
        ENTITY_SPECS,
        ROOM_SIZE_M,
        SURFACE_THICKNESS_M,
        EntitySpec,
    )


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _json_write(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _flatten_physics_stage(stage: Any) -> tuple[Any, int, int]:
    """Freeze composition and remove render-only external asset values."""

    from pxr import Sdf, Usd

    layer = stage.Flatten()
    frozen_stage = Usd.Stage.Open(layer)
    removed_asset_attributes = 0
    removed_asset_metadata = 0
    for prim in frozen_stage.TraverseAll():
        if prim.GetAssetInfoByKey("identifier") is not None:
            prim.ClearAssetInfoByKey("identifier")
            removed_asset_metadata += 1
        for attribute in prim.GetAttributes():
            if attribute.GetTypeName() in (Sdf.ValueTypeNames.Asset, Sdf.ValueTypeNames.AssetArray):
                attribute.Clear()
                removed_asset_attributes += 1
    dependencies = layer_asset_dependencies(layer)
    if dependencies:
        raise RuntimeError("flattened residential physics stage retained external dependencies")
    return layer, removed_asset_attributes, removed_asset_metadata


def _descendants(stage: Any, root_path: str) -> list[Any]:
    prefix = f"{root_path}/"
    return [
        prim
        for prim in stage.Traverse()
        if str(prim.GetPath()) == root_path or str(prim.GetPath()).startswith(prefix)
    ]


def _world_pose(prim: Any) -> dict[str, list[float]]:
    from pxr import UsdGeom

    transform = UsdGeom.XformCache().GetLocalToWorldTransform(prim)
    translation = transform.ExtractTranslation()
    quaternion = transform.ExtractRotationQuat()
    imaginary = quaternion.GetImaginary()
    orientation = [
        float(imaginary[0]),
        float(imaginary[1]),
        float(imaginary[2]),
        float(quaternion.GetReal()),
    ]
    norm = math.sqrt(sum(component * component for component in orientation))
    if not math.isfinite(norm) or norm < 1e-9:
        raise RuntimeError(f"invalid orientation for {prim.GetPath()}")
    return {
        "position_m": [float(value) for value in translation],
        "orientation_quaternion_xyzw": [value / norm for value in orientation],
    }


def _world_bounds(prim: Any) -> dict[str, list[float]]:
    from pxr import Usd, UsdGeom

    cache = UsdGeom.BBoxCache(
        Usd.TimeCode.Default(),
        [UsdGeom.Tokens.default_, UsdGeom.Tokens.render, UsdGeom.Tokens.proxy],
    )
    bounds = cache.ComputeWorldBound(prim).ComputeAlignedRange()
    minimum = [float(value) for value in bounds.GetMin()]
    maximum = [float(value) for value in bounds.GetMax()]
    return {
        "minimum_m": minimum,
        "maximum_m": maximum,
        "dimensions_m": [maximum[index] - minimum[index] for index in range(3)],
    }


def _volume(prim: Any) -> float:
    dimensions = _world_bounds(prim)["dimensions_m"]
    return dimensions[0] * dimensions[1] * dimensions[2]


def _define_surface(
    stage: Any,
    *,
    path: str,
    position: tuple[float, float, float],
    dimensions: tuple[float, float, float],
) -> None:
    from pxr import Gf, UsdGeom, UsdPhysics

    cube = UsdGeom.Cube.Define(stage, path)
    cube.CreateSizeAttr(1.0)
    cube.AddTranslateOp().Set(Gf.Vec3d(*position))
    cube.AddScaleOp().Set(Gf.Vec3d(*dimensions))
    cube.CreateDisplayColorAttr().Set([Gf.Vec3f(0.45, 0.48, 0.52)])
    UsdPhysics.CollisionAPI.Apply(cube.GetPrim())


def _define_room(stage: Any) -> None:
    width, depth, height = ROOM_SIZE_M
    thickness = SURFACE_THICKNESS_M
    _define_surface(
        stage,
        path="/World/Room/Floor",
        position=(0.0, 0.0, -thickness / 2),
        dimensions=(width, depth, thickness),
    )
    _define_surface(
        stage,
        path="/World/Room/BackWall",
        position=(0.0, -depth / 2, height / 2),
        dimensions=(width, thickness, height),
    )
    for name, x in (("LeftWall", -width / 2), ("RightWall", width / 2)):
        _define_surface(
            stage,
            path=f"/World/Room/{name}",
            position=(x, 0.0, height / 2),
            dimensions=(thickness, depth, height),
        )


def _add_entity(stage: Any, asset_root: str, spec: EntitySpec) -> None:
    from isaacsim.core.experimental.utils.semantics import add_labels
    from pxr import Gf, Sdf, UsdGeom

    entity = UsdGeom.Xform.Define(stage, spec.prim_path)
    prim = entity.GetPrim()
    prim.GetReferences().AddReference(f"{asset_root}/{spec.asset_path}")
    entity.AddTranslateOp().Set(Gf.Vec3d(*spec.position_m))
    if spec.rotation_z_degrees:
        entity.AddRotateZOp().Set(spec.rotation_z_degrees)
    if spec.uniform_scale != 1.0:
        entity.AddScaleOp().Set(Gf.Vec3f(*(spec.uniform_scale,) * 3))
    prim.CreateAttribute("benchmark:entityId", Sdf.ValueTypeNames.String).Set(spec.entity_id)
    prim.CreateAttribute("lodge:entityId", Sdf.ValueTypeNames.String).Set(spec.entity_id)
    prim.CreateAttribute("benchmark:semanticClass", Sdf.ValueTypeNames.String).Set(
        spec.semantic_class
    )
    add_labels(prim, labels=spec.semantic_class, taxonomy="class")


def _joint_record(prim: Any) -> dict[str, Any]:
    record: dict[str, Any] = {"prim_path": str(prim.GetPath()), "type": prim.GetTypeName()}
    for source, target in (
        ("physics:axis", "axis"),
        ("physics:lowerLimit", "lower_limit"),
        ("physics:upperLimit", "upper_limit"),
    ):
        attribute = prim.GetAttribute(source)
        if attribute.IsValid() and attribute.HasAuthoredValueOpinion():
            record[target] = attribute.Get()
    return record


def _validate_joint_targets(stage: Any, entity_key: str, joints: list[Any]) -> None:
    missing = []
    for joint in joints:
        for relationship_name in ("physics:body0", "physics:body1"):
            relationship = joint.GetRelationship(relationship_name)
            if not relationship.IsValid():
                continue
            for target in relationship.GetTargets():
                if not stage.GetPrimAtPath(target).IsValid():
                    missing.append(
                        {
                            "joint": str(joint.GetPath()),
                            "relationship": relationship_name,
                            "target": str(target),
                        }
                    )
    if missing:
        raise RuntimeError(f"{entity_key} contains dangling joint targets: {missing}")


def _anchor_to_world(stage: Any, spec: EntitySpec, body: Any, has_articulation: bool) -> str:
    from pxr import Gf, Sdf, UsdPhysics

    pose = _world_pose(body)
    position = pose["position_m"]
    x, y, z, w = pose["orientation_quaternion_xyzw"]
    joint = UsdPhysics.FixedJoint.Define(stage, f"/World/Anchors/{spec.key}")
    joint.CreateBody1Rel().SetTargets([Sdf.Path(str(body.GetPath()))])
    joint.CreateLocalPos0Attr().Set(Gf.Vec3f(*position))
    joint.CreateLocalRot0Attr().Set(Gf.Quatf(w, Gf.Vec3f(x, y, z)))
    joint.CreateLocalPos1Attr().Set(Gf.Vec3f(0.0))
    joint.CreateLocalRot1Attr().Set(Gf.Quatf(1.0))
    root = stage.GetPrimAtPath(spec.prim_path)
    if root.HasAPI(UsdPhysics.ArticulationRootAPI):
        root.RemoveAPI(UsdPhysics.ArticulationRootAPI)
    if has_articulation:
        UsdPhysics.ArticulationRootAPI.Apply(joint.GetPrim())
    return str(joint.GetPath())


def _inspect_entity(stage: Any, spec: EntitySpec) -> dict[str, Any]:
    from pxr import UsdPhysics

    root = stage.GetPrimAtPath(spec.prim_path)
    if not root.IsValid():
        raise RuntimeError(f"entity reference did not compose: {spec.key}")
    descendants = _descendants(stage, spec.prim_path)
    rigid_bodies = [prim for prim in descendants if prim.HasAPI(UsdPhysics.RigidBodyAPI)]
    joints = [prim for prim in descendants if prim.IsA(UsdPhysics.Joint)]
    materials = [prim for prim in descendants if prim.HasAPI(UsdPhysics.MaterialAPI)]
    _validate_joint_targets(stage, spec.key, joints)
    if len(rigid_bodies) < spec.minimum_rigid_bodies:
        raise RuntimeError(
            f"{spec.key} has {len(rigid_bodies)} rigid bodies; "
            f"expected at least {spec.minimum_rigid_bodies}"
        )
    if len(joints) < spec.minimum_joints:
        raise RuntimeError(
            f"{spec.key} has {len(joints)} joints; expected at least {spec.minimum_joints}"
        )
    observation_prim = max(rigid_bodies, key=_volume)
    root.CreateRelationship(OBSERVATION_PRIM_RELATIONSHIP).SetTargets([observation_prim.GetPath()])
    anchor_joint_path = None
    if spec.anchored:
        anchor_joint_path = _anchor_to_world(
            stage,
            spec,
            observation_prim,
            has_articulation=bool(joints),
        )
    return {
        "entity_id": spec.entity_id,
        "key": spec.key,
        "semantic_class": spec.semantic_class,
        "prim_path": spec.prim_path,
        "asset_path": spec.asset_path,
        "observation_prim_path": str(observation_prim.GetPath()),
        "anchor_joint_prim_path": anchor_joint_path,
        "rigid_body_prim_paths": [str(prim.GetPath()) for prim in rigid_bodies],
        "joints": [_joint_record(prim) for prim in joints],
        "physics_material_prim_paths": [str(prim.GetPath()) for prim in materials],
        "initial_pose": _world_pose(observation_prim),
        "initial_bounds": _world_bounds(root),
    }


def _validate_settling(records: list[dict[str, Any]]) -> dict[str, Any]:
    by_key = {record["key"]: record for record in records}
    checks = []
    for cup_key, support_key in (("work_cup", "island"), ("counter_cup", "cabinet")):
        cup = by_key[cup_key]
        support = by_key[support_key]
        initial_bottom = cup["initial_bounds"]["minimum_m"][2]
        final_bottom = cup["settled_bounds"]["minimum_m"][2]
        support_top = support["settled_bounds"]["maximum_m"][2]
        drop = initial_bottom - final_bottom
        gap = abs(final_bottom - support_top)
        if drop < 0.04:
            raise RuntimeError(f"{cup_key} did not fall under gravity")
        if gap > 0.04:
            raise RuntimeError(
                f"{cup_key} did not settle on {support_key}; support gap is {gap:.4f}m"
            )
        checks.append(
            {
                "entity": cup_key,
                "support": support_key,
                "drop_m": drop,
                "support_gap_m": gap,
            }
        )
    fridge = by_key["refrigerator"]["settled_bounds"]
    contained = by_key["fridge_cup"]["settled_bounds"]
    shelf_top = by_key["refrigerator"]["manipulation_collision"]["shelf_top_m"]
    margin = 0.03
    if any(
        contained["minimum_m"][axis] < fridge["minimum_m"][axis] - margin
        or contained["maximum_m"][axis] > fridge["maximum_m"][axis] + margin
        for axis in range(3)
    ):
        raise RuntimeError(
            "fridge_cup did not remain physically contained by refrigerator: "
            f"cup_bounds={contained}, refrigerator_bounds={fridge}, margin_m={margin}"
        )
    support_gap = abs(contained["minimum_m"][2] - shelf_top)
    if support_gap > 0.04:
        raise RuntimeError(
            "fridge_cup did not settle on the refrigerator shelf: "
            f"cup_bottom_m={contained['minimum_m'][2]}, shelf_top_m={shelf_top}, "
            f"support_gap_m={support_gap}"
        )
    checks.append(
        {
            "entity": "fridge_cup",
            "container": "refrigerator",
            "contained_after_settling": True,
            "support": "refrigerator_shelf",
            "support_gap_m": support_gap,
        }
    )
    return {"status": "passed", "checks": checks}


def _validate_capture_stability(stage: Any, records: list[dict[str, Any]]) -> float:
    maximum_drift = 0.0
    for record in records:
        observation_prim = stage.GetPrimAtPath(record["observation_prim_path"])
        captured_pose = _world_pose(observation_prim)
        drift = math.dist(
            record["settled_pose"]["position_m"],
            captured_pose["position_m"],
        )
        maximum_drift = max(maximum_drift, drift)
        record["captured_pose"] = captured_pose
    if maximum_drift > 0.002:
        raise RuntimeError(
            f"entity poses drifted {maximum_drift:.4f}m while capturing paused observations"
        )
    return maximum_drift


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--headless", action="store_true")
    parser.add_argument("--settling-frames", type=int, default=240)
    args, _unknown = parser.parse_known_args()
    if args.settling_frames < 60 or args.settling_frames > 1200:
        parser.error("settling frames must be between 60 and 1200")
    args.output_dir.mkdir(parents=True, mode=0o700, exist_ok=True)
    if any(args.output_dir.iterdir()):
        parser.error("output directory must be empty so evidence cannot be overwritten")

    from isaacsim import SimulationApp

    simulation_app = SimulationApp({"headless": args.headless})
    exit_code = 0
    try:
        import isaacsim.core.experimental.utils.app as app_utils
        import omni.usd
        from isaacsim.core.simulation_manager import SimulationManager
        from isaacsim.core.version import get_version
        from isaacsim.storage.native import get_assets_root_path
        from pxr import Gf, UsdGeom, UsdLux, UsdPhysics

        started_at = datetime.now(timezone.utc)
        context = omni.usd.get_context()
        context.new_stage()
        stage = context.get_stage()
        UsdGeom.SetStageMetersPerUnit(stage, 1.0)
        UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
        world = UsdGeom.Xform.Define(stage, "/World")
        stage.SetDefaultPrim(world.GetPrim())
        UsdGeom.Xform.Define(stage, "/World/Room")
        UsdGeom.Xform.Define(stage, "/World/Entities")
        UsdGeom.Xform.Define(stage, "/World/Anchors")
        _define_room(stage)
        physics_scene = UsdPhysics.Scene.Define(stage, "/World/PhysicsScene")
        physics_scene.CreateGravityDirectionAttr().Set(Gf.Vec3f(0.0, 0.0, -1.0))
        physics_scene.CreateGravityMagnitudeAttr().Set(9.81)
        dome = UsdLux.DomeLight.Define(stage, "/World/DomeLight")
        dome.CreateIntensityAttr().Set(800.0)
        key_light = UsdLux.DistantLight.Define(stage, "/World/KeyLight")
        key_light.CreateIntensityAttr().Set(2500.0)
        key_light.CreateAngleAttr().Set(1.0)

        asset_root = f"{get_assets_root_path().rstrip('/')}{ASSET_ROOT_SUFFIX}"
        for spec in ENTITY_SPECS:
            _add_entity(stage, asset_root, spec)
        app_utils.update_app(steps=30)
        records = [_inspect_entity(stage, spec) for spec in ENTITY_SPECS]
        refrigerator_record = next(record for record in records if record["key"] == "refrigerator")
        fridge_cup_record = next(record for record in records if record["key"] == "fridge_cup")
        refrigerator_record["manipulation_collision"] = (
            configure_refrigerator_manipulation_collision(
                stage,
                refrigerator_record,
                excluded_body_paths=[fridge_cup_record["observation_prim_path"]],
            )
        )
        app_utils.update_app(steps=30)

        SimulationManager.setup_simulation(dt=1.0 / 60.0, device="cpu")
        app_utils.play()
        app_utils.update_app(steps=20)
        for _ in range(args.settling_frames):
            simulation_app.update()
        app_utils.pause()

        for record in records:
            root = stage.GetPrimAtPath(record["prim_path"])
            observation_prim = stage.GetPrimAtPath(record["observation_prim_path"])
            record["settled_pose"] = _world_pose(observation_prim)
            record["settled_bounds"] = _world_bounds(root)
        physics_attestation = _validate_settling(records)

        sensor_packet = capture_views(args.output_dir)
        physics_attestation["maximum_capture_drift_m"] = _validate_capture_stability(stage, records)
        sensor_packet_path = args.output_dir / "sensor_packet.json"
        _json_write(sensor_packet_path, sensor_packet)
        scene_path = args.output_dir / "residential_scene.usda"
        armed_collision_replacements = arm_collision_replacements(stage)
        frozen_layer, removed_asset_attributes, removed_asset_metadata = _flatten_physics_stage(
            stage
        )
        if not frozen_layer.Export(str(scene_path)):
            raise RuntimeError("failed to export flattened residential benchmark stage")
        with scene_path.open("rb") as exported_scene:
            if any(b"@" in chunk for chunk in iter(lambda: exported_scene.read(1024 * 1024), b"")):
                raise RuntimeError("flattened residential physics stage retained asset paths")

        artifact_files = sorted(path for path in args.output_dir.rglob("*") if path.is_file())
        isaac_asset_root = asset_root.rsplit(ASSET_ROOT_SUFFIX, 1)[0]
        manifest = {
            "benchmark_id": BENCHMARK_ID,
            "status": "passed",
            "started_at": started_at.isoformat(),
            "completed_at": datetime.now(timezone.utc).isoformat(),
            "isaac_version": list(get_version()),
            "physics_dt_seconds": 1.0 / 60.0,
            "stage_composition": "flattened",
            "removed_external_asset_attributes": removed_asset_attributes,
            "removed_external_asset_metadata": removed_asset_metadata,
            "settling_frames": args.settling_frames,
            "asset_root": asset_root,
            "asset_license_path": f"{isaac_asset_root}/Isaac/Environments/LICENSE",
            "room_dimensions_m": list(ROOM_SIZE_M),
            "entities": records,
            "physics_attestation": physics_attestation,
            "armed_collision_replacement_paths": armed_collision_replacements,
            "sensor_packet_path": sensor_packet_path.name,
            "artifacts": {
                str(path.relative_to(args.output_dir)): {
                    "bytes": path.stat().st_size,
                    "sha256": _sha256(path),
                }
                for path in artifact_files
            },
        }
        manifest_path = args.output_dir / "manifest.json"
        _json_write(manifest_path, manifest)
        print(json.dumps(manifest, indent=2, sort_keys=True))
        app_utils.stop()
        return 0
    except BaseException:
        exit_code = 1
        traceback.print_exc()
        raise
    finally:
        simulation_app.close(exit_code=exit_code)


if __name__ == "__main__":
    raise SystemExit(main())
