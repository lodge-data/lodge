"""Instantiate a verified Lodge world scene in an active Isaac USD stage."""

from __future__ import annotations

import hashlib
import math
import time
from pathlib import Path
from typing import Any

try:
    from .world_scene_stage_plan import build_stage_plan
except ImportError:
    from world_scene_stage_plan import build_stage_plan  # type: ignore[no-redef]

CONVERSION_TIMEOUT_SECONDS = 180.0


def instantiate_world_scene(
    stage: Any,
    scene: dict[str, Any],
    *,
    request_path: Path,
    excluded_entity_ids: set[str],
    entity_overrides: dict[str, dict[str, Any]] | None = None,
    app_utils: Any,
    simulation_app: Any,
) -> dict[str, Any]:
    """Add the observed scan and non-role entity geometry to ``stage``."""

    from pxr import Gf, Usd, UsdGeom, UsdPhysics

    world_root = request_path.resolve().parent / "world"
    plan = build_stage_plan(
        scene,
        world_root=world_root,
        excluded_entity_ids=excluded_entity_ids,
        entity_overrides=entity_overrides,
    )
    app_utils.enable_extension("omni.kit.asset_converter")
    simulation_app.update()
    cache_dir = world_root / "usd"
    _prepare_cache_directory(cache_dir, world_root=world_root)
    UsdGeom.Xform.Define(stage, plan["root_prim_path"])
    UsdGeom.Xform.Define(stage, f"{plan['root_prim_path']}/Entities")

    site = plan["site_model"]
    site_usd = _converted_usd(site["asset"], cache_dir, simulation_app=simulation_app)
    site_xform, _site_asset_prim = _normalized_asset_reference(
        stage,
        root_path=site["prim_path"],
        asset_usd=site_usd,
        label="observed site model",
        gf=Gf,
        usd=Usd,
        usd_geom=UsdGeom,
    )
    site_prim = site_xform.GetPrim()
    site_prim.SetCustomDataByKey("lodge_site_model_id", site["id"])
    simulation_app.update()

    collider_count = 0
    instantiated: list[dict[str, str]] = []
    for entity in plan["entities"]:
        geometry = entity["geometry"]
        scale: list[float] | None = None
        local_bounds: dict[str, list[float]]
        if geometry["kind"] == "box":
            cube = UsdGeom.Cube.Define(stage, entity["prim_path"])
            cube.CreateSizeAttr(1.0)
            xform = cube
            scale = geometry["dimensions_m"]
            local_bounds = {
                "minimum_m": [-value / 2 for value in scale],
                "maximum_m": [value / 2 for value in scale],
            }
            collision_prim = cube.GetPrim()
            UsdPhysics.CollisionAPI.Apply(collision_prim)
            collider_count += 1
        else:
            asset_usd = _converted_usd(
                geometry["asset"],
                cache_dir,
                simulation_app=simulation_app,
            )
            xform, asset_prim = _normalized_asset_reference(
                stage,
                root_path=entity["prim_path"],
                asset_usd=asset_usd,
                label=f"entity geometry {entity['entity_id']}",
                gf=Gf,
                usd=Usd,
                usd_geom=UsdGeom,
            )
            asset_path = str(asset_prim.GetPath())
            simulation_app.update()
            local_bounds = _local_bounds(xform.GetPrim(), usd=Usd, usd_geom=UsdGeom)
            added_colliders = _apply_static_mesh_collisions(
                stage,
                root_path=asset_path,
                usd_physics=UsdPhysics,
            )
            if added_colliders == 0:
                raise RuntimeError(f"entity GLB contains no collidable mesh: {entity['entity_id']}")
            collider_count += added_colliders
        xform.AddTranslateOp().Set(Gf.Vec3d(*entity["position_m"]))
        qx, qy, qz, qw = entity["orientation_quaternion_xyzw"]
        xform.AddOrientOp().Set(Gf.Quatf(qw, Gf.Vec3f(qx, qy, qz)))
        if scale is not None:
            xform.AddScaleOp().Set(Gf.Vec3d(*scale))
        prim = xform.GetPrim()
        prim.SetCustomDataByKey("lodge_entity_id", entity["entity_id"])
        if isinstance(entity["canonical_name"], str):
            prim.SetCustomDataByKey("lodge_canonical_name", entity["canonical_name"])
        instantiated.append(
            {
                "entity_id": entity["entity_id"],
                "prim_path": entity["prim_path"],
                "geometry_kind": geometry["kind"],
                "local_bounds_m": local_bounds,
            }
        )
    simulation_app.update()
    return {
        "root_prim_path": plan["root_prim_path"],
        "site_model_prim_path": site["prim_path"],
        "site_model_source_sha256": site["asset"]["sha256"],
        "instantiated_entities": instantiated,
        "skipped_entities": plan["skipped_entities"],
        "static_collider_count": collider_count,
    }


def _converted_usd(asset: dict[str, str], cache_dir: Path, *, simulation_app: Any) -> str:
    source = Path(asset["path"])
    if _sha256_file(source) != asset["sha256"]:
        raise ValueError(f"world asset changed after verification: {source.name}")
    output = cache_dir / f"{asset['sha256']}.usd"
    if output.is_symlink() or (output.exists() and not output.is_file()):
        raise ValueError("Isaac USD conversion cache path is unsafe")
    if output.is_file():
        return str(output)

    from omni.kit.asset_converter.impl.context import AssetConverterContext
    from omni.kit.asset_converter.impl.extension import get_instance
    from omni.kit.async_engine import run_coroutine

    context = AssetConverterContext()
    context.disable_instancing = True
    context.single_mesh = True
    manager = get_instance()
    task = manager.create_converter_task(str(source), str(output), None, context)
    future = run_coroutine(task.wait_until_finished())
    deadline = time.monotonic() + CONVERSION_TIMEOUT_SECONDS
    while not future.done() and time.monotonic() < deadline:
        simulation_app.update()
    if not future.done():
        future.cancel()
        raise TimeoutError(f"Isaac asset conversion timed out: {source.name}")
    if not future.result() or not output.is_file():
        raise RuntimeError(f"Isaac could not convert world asset: {source.name}")
    return str(output)


def _apply_static_mesh_collisions(
    stage: Any,
    *,
    root_path: str,
    usd_physics: Any,
) -> int:
    from pxr import Usd, UsdGeom

    root = stage.GetPrimAtPath(root_path)
    count = 0
    for prim in Usd.PrimRange(root):
        if prim == root:
            continue
        if not prim.IsA(UsdGeom.Mesh):
            continue
        usd_physics.CollisionAPI.Apply(prim)
        mesh_collision = usd_physics.MeshCollisionAPI.Apply(prim)
        mesh_collision.CreateApproximationAttr().Set("none")
        count += 1
    if count == 0 and root.IsValid() and root.IsA(UsdGeom.Mesh):
        usd_physics.CollisionAPI.Apply(root)
        count = 1
    return count


def _local_bounds(prim: Any, *, usd: Any, usd_geom: Any) -> dict[str, list[float]]:
    cache = usd_geom.BBoxCache(
        usd.TimeCode.Default(),
        [usd_geom.Tokens.default_, usd_geom.Tokens.render, usd_geom.Tokens.proxy],
    )
    aligned = cache.ComputeLocalBound(prim).ComputeAlignedRange()
    minimum = [float(value) for value in aligned.GetMin()]
    maximum = [float(value) for value in aligned.GetMax()]
    if (
        len(minimum) != 3
        or len(maximum) != 3
        or any(not math.isfinite(value) for value in [*minimum, *maximum])
    ):
        raise RuntimeError(f"entity geometry has invalid local bounds: {prim.GetPath()}")
    if any(lower >= upper for lower, upper in zip(minimum, maximum, strict=True)):
        raise RuntimeError(f"entity geometry has empty local bounds: {prim.GetPath()}")
    return {"minimum_m": minimum, "maximum_m": maximum}


def _asset_unit_scale(
    asset_usd: str,
    *,
    target_stage: Any,
    usd: Any,
    usd_geom: Any,
) -> float:
    asset_stage = usd.Stage.Open(asset_usd)
    if asset_stage is None:
        raise RuntimeError(f"converted entity geometry is not a readable USD stage: {asset_usd}")
    source_units = float(usd_geom.GetStageMetersPerUnit(asset_stage))
    target_units = float(usd_geom.GetStageMetersPerUnit(target_stage))
    scale = source_units / target_units
    if not all(math.isfinite(value) and value > 0 for value in (source_units, target_units, scale)):
        raise RuntimeError("entity geometry has invalid stage-unit metadata")
    if not 1e-6 <= scale <= 1e6:
        raise RuntimeError("entity geometry stage-unit conversion is outside safe bounds")
    return scale


def _asset_up_axis_rotation_x_degrees(
    asset_usd: str,
    *,
    target_stage: Any,
    usd: Any,
    usd_geom: Any,
) -> float:
    asset_stage = usd.Stage.Open(asset_usd)
    if asset_stage is None:
        raise RuntimeError(f"converted entity geometry is not a readable USD stage: {asset_usd}")
    source_axis = usd_geom.GetStageUpAxis(asset_stage)
    target_axis = usd_geom.GetStageUpAxis(target_stage)
    if source_axis == target_axis:
        return 0.0
    if source_axis == usd_geom.Tokens.y and target_axis == usd_geom.Tokens.z:
        return 90.0
    if source_axis == usd_geom.Tokens.z and target_axis == usd_geom.Tokens.y:
        return -90.0
    raise RuntimeError(
        f"unsupported converted asset up-axis normalization: {source_axis} to {target_axis}"
    )


def _normalized_asset_reference(
    stage: Any,
    *,
    root_path: str,
    asset_usd: str,
    label: str,
    gf: Any,
    usd: Any,
    usd_geom: Any,
) -> tuple[Any, Any]:
    root = usd_geom.Xform.Define(stage, root_path)
    units = usd_geom.Xform.Define(stage, f"{root_path}/AssetUnits")
    asset = usd_geom.Xform.Define(stage, f"{root_path}/AssetUnits/Asset").GetPrim()
    if not asset.GetReferences().AddReference(asset_usd):
        raise RuntimeError(f"Isaac rejected the {label} reference")
    scale = _asset_unit_scale(
        asset_usd,
        target_stage=stage,
        usd=usd,
        usd_geom=usd_geom,
    )
    rotation_x = _asset_up_axis_rotation_x_degrees(
        asset_usd,
        target_stage=stage,
        usd=usd,
        usd_geom=usd_geom,
    )
    if rotation_x:
        units.AddRotateXOp().Set(rotation_x)
    units.AddScaleOp().Set(gf.Vec3d(scale, scale, scale))
    return root, asset


def _prepare_cache_directory(cache_dir: Path, *, world_root: Path) -> None:
    if cache_dir.is_symlink() or (cache_dir.exists() and not cache_dir.is_dir()):
        raise ValueError("Isaac USD conversion cache directory is unsafe")
    cache_dir.mkdir(mode=0o700, exist_ok=True)
    if not cache_dir.resolve().is_relative_to(world_root.resolve()):
        raise ValueError("Isaac USD conversion cache escapes the task directory")


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


__all__ = ["instantiate_world_scene"]
