#!/usr/bin/env python3
"""Capture a complete installed Isaac environment as calibrated RGB-D evidence."""

from __future__ import annotations

import argparse
import json
import math
import traceback
from pathlib import Path
from typing import Any, Sequence
from uuid import NAMESPACE_URL, uuid5

try:
    from .calibrated_rgbd_capture import CameraView, capture_views
    from .glb_entity_identity import validate_relative_usd_asset_path
except ImportError:
    from calibrated_rgbd_capture import CameraView, capture_views
    from glb_entity_identity import validate_relative_usd_asset_path


def environment_camera_views(
    minimum_m: Sequence[float], maximum_m: Sequence[float]
) -> tuple[CameraView, ...]:
    if len(minimum_m) != 3 or len(maximum_m) != 3:
        raise ValueError("environment bounds must be three-dimensional")
    values = [float(value) for value in [*minimum_m, *maximum_m]]
    if not all(math.isfinite(value) for value in values):
        raise ValueError("environment bounds must be finite")
    minimum = values[:3]
    maximum = values[3:]
    dimensions = [maximum[index] - minimum[index] for index in range(3)]
    if any(value <= 0 or value > 1000 for value in dimensions):
        raise ValueError(
            "environment bounds must be positive and at most one kilometre: "
            f"minimum={minimum}, maximum={maximum}, dimensions={dimensions}"
        )
    center = [(minimum[index] + maximum[index]) / 2 for index in range(3)]
    width, depth, height = dimensions
    span = max(width, depth)
    eye_z = min(max(minimum[2] + 1.6, center[2]), maximum[2] - 0.2)
    overview_z = maximum[2] + max(height * 0.45, span * 0.32)
    look_z = minimum[2] + min(height * 0.35, 2.0)
    look_at = (center[0], center[1], look_z)
    return (
        CameraView(
            "overview_north",
            (center[0], maximum[1] + depth * 0.35, overview_z),
            look_at,
        ),
        CameraView(
            "overview_south",
            (center[0], minimum[1] - depth * 0.35, overview_z),
            look_at,
        ),
        CameraView(
            "overview_east",
            (maximum[0] + width * 0.35, center[1], overview_z),
            look_at,
        ),
        CameraView(
            "overview_west",
            (minimum[0] - width * 0.35, center[1], overview_z),
            look_at,
        ),
        CameraView(
            "interior_north",
            (center[0], center[1] - depth * 0.18, eye_z),
            (center[0], maximum[1], eye_z),
        ),
        CameraView(
            "interior_south",
            (center[0], center[1] + depth * 0.18, eye_z),
            (center[0], minimum[1], eye_z),
        ),
        CameraView(
            "interior_east",
            (center[0] - width * 0.18, center[1], eye_z),
            (maximum[0], center[1], eye_z),
        ),
        CameraView(
            "interior_west",
            (center[0] + width * 0.18, center[1], eye_z),
            (minimum[0], center[1], eye_z),
        ),
    )


def _environment_bounds(stage: Any, root_path: str) -> tuple[list[float], list[float]]:
    from pxr import Usd, UsdGeom

    root = stage.GetPrimAtPath(root_path)
    bounds = (
        UsdGeom.BBoxCache(
            Usd.TimeCode.Default(),
            [UsdGeom.Tokens.default_, UsdGeom.Tokens.render],
        )
        .ComputeWorldBound(root)
        .ComputeAlignedRange()
    )
    return [float(value) for value in bounds.GetMin()], [float(value) for value in bounds.GetMax()]


def _entity_inventory(
    stage: Any,
    *,
    asset_path: str,
    root_path: str,
) -> dict[str, Any]:
    from pxr import Usd, UsdGeom

    root = stage.GetPrimAtPath(root_path)
    cache = UsdGeom.BBoxCache(
        Usd.TimeCode.Default(),
        [UsdGeom.Tokens.default_, UsdGeom.Tokens.render],
    )
    candidates = []
    for prim in Usd.PrimRange(root):
        if prim == root or not prim.IsActive() or not prim.IsA(UsdGeom.Xformable):
            continue
        kind = str(prim.GetMetadata("kind") or "").strip().lower()
        if kind not in {"assembly", "component", "group", "subcomponent"} and not (
            prim.HasAuthoredReferences() or prim.HasAuthoredPayloads()
        ):
            continue
        bounds = cache.ComputeWorldBound(prim).ComputeAlignedRange()
        minimum = [float(value) for value in bounds.GetMin()]
        maximum = [float(value) for value in bounds.GetMax()]
        if not all(math.isfinite(value) for value in [*minimum, *maximum]) or any(
            lower >= upper for lower, upper in zip(minimum, maximum, strict=True)
        ):
            continue
        prim_path = str(prim.GetPath())
        candidates.append(
            {
                "entity_id": str(uuid5(NAMESPACE_URL, f"{asset_path}:{prim_path}")),
                "canonical_name": str(prim.GetDisplayName() or prim.GetName())
                .replace("_", " ")
                .strip(),
                "entity_type": kind or prim.GetTypeName().lower() or "physical_object",
                "prim_path": prim_path,
                "minimum_m": minimum,
                "maximum_m": maximum,
            }
        )
    if len(candidates) > 10_000:
        raise RuntimeError("Isaac environment exposes more than 10,000 entity candidates")
    return {
        "schema": "lodge.isaac-entity-inventory.v1",
        "facility_entity_id": str(uuid5(NAMESPACE_URL, f"{asset_path}:{root_path}")),
        "facility_prim_path": root_path,
        "entities": sorted(candidates, key=lambda item: item["prim_path"]),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--environment-path", required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--source-meters-per-unit", type=float)
    parser.add_argument("--headless", action="store_true")
    args, _unknown = parser.parse_known_args()
    try:
        environment_path = validate_relative_usd_asset_path(args.environment_path)
    except ValueError as error:
        parser.error(str(error))
    if args.source_meters_per_unit is not None and not (
        math.isfinite(args.source_meters_per_unit) and 1e-6 <= args.source_meters_per_unit <= 10.0
    ):
        parser.error("source meters per unit must be between 0.000001 and 10")
    args.output_dir.mkdir(parents=True, mode=0o700, exist_ok=False)

    from isaacsim import SimulationApp

    simulation_app = SimulationApp({"headless": args.headless})
    exit_code = 0
    try:
        import isaacsim.core.experimental.utils.app as app_utils
        import omni.usd
        from isaacsim.storage.native import get_assets_root_path
        from pxr import Gf, Usd, UsdGeom

        asset_root = get_assets_root_path()
        if not asset_root:
            raise RuntimeError("Isaac assets root is unavailable")
        stage = omni.usd.get_context().get_stage()
        target_meters_per_unit = 1.0
        UsdGeom.SetStageMetersPerUnit(stage, target_meters_per_unit)
        UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
        asset_url = f"{asset_root.rstrip('/')}/{environment_path}"
        asset_stage = Usd.Stage.Open(asset_url)
        if asset_stage is None:
            raise RuntimeError("Isaac environment asset could not be opened")
        source_meters_per_unit = args.source_meters_per_unit or float(
            UsdGeom.GetStageMetersPerUnit(asset_stage)
        )
        environment = UsdGeom.Xform.Define(stage, "/World/Environment")
        environment.AddScaleOp().Set(
            Gf.Vec3d(*(source_meters_per_unit / target_meters_per_unit,) * 3)
        )
        asset = UsdGeom.Xform.Define(stage, "/World/Environment/Asset")
        asset.GetPrim().GetReferences().AddReference(asset_url)
        app_utils.update_app(steps=120)
        minimum, maximum = _environment_bounds(stage, "/World/Environment")
        inventory = _entity_inventory(
            stage,
            asset_path=environment_path,
            root_path="/World/Environment/Asset",
        )
        (args.output_dir / "entity_inventory.json").write_text(
            json.dumps(inventory, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        packet = capture_views(
            args.output_dir,
            environment_camera_views(minimum, maximum),
        )
        (args.output_dir / "sensor_packet.json").write_text(
            json.dumps(packet, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        result = {
            "environment_path": environment_path,
            "minimum_m": minimum,
            "maximum_m": maximum,
            "capture_count": len(packet["captures"]),
            "entity_count": len(inventory["entities"]),
            "source_meters_per_unit": source_meters_per_unit,
        }
        (args.output_dir / "capture_manifest.json").write_text(
            json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        print(json.dumps(result, indent=2, sort_keys=True))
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
