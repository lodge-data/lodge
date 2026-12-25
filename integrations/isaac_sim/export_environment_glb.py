#!/usr/bin/env python3
"""Export an installed Isaac USD environment to a browser-renderable GLB."""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import traceback
from pathlib import Path
from typing import Any, Mapping

try:
    from .glb_entity_identity import (
        read_glb_document,
        validate_relative_usd_asset_path,
        write_glb_document,
    )
except ImportError:
    from glb_entity_identity import (
        read_glb_document,
        validate_relative_usd_asset_path,
        write_glb_document,
    )


_COLOR_INPUTS = (
    "color_albedo",
    "coloralbedo",
    "diffuse_color_constant",
    "diffusecolorconstant",
    "diffuse_color",
    "diffusecolor",
    "base_color",
    "basecolor",
    "albedo",
    "color",
)


async def _convert(source: str, destination: Path) -> None:
    import omni.kit.asset_converter as converter

    context = converter.AssetConverterContext()
    context.embed_textures = True
    context.bake_mdl_material = True
    context.export_separate_gltf = False
    context.export_preview_surface = True
    context.keep_all_materials = True
    context.ignore_camera = True
    context.ignore_light = True
    context.use_meter_as_world_unit = True
    task = converter.get_instance().create_converter_task(
        source,
        str(destination),
        lambda current, total: print(f"asset conversion {current}/{total}"),
        context,
    )
    if not await task.wait_until_finished():
        raise RuntimeError(
            f"Isaac asset conversion failed ({task.get_status()}): {task.get_error_message()}"
        )


def _finite_color(value: Any) -> tuple[float, float, float, float] | None:
    try:
        values = [float(component) for component in value]
    except (TypeError, ValueError):
        return None
    if len(values) not in {3, 4} or not all(math.isfinite(component) for component in values):
        return None
    alpha = values[3] if len(values) == 4 else 1.0
    if any(component < 0 or component > 1 for component in [*values[:3], alpha]):
        return None
    return values[0], values[1], values[2], alpha


def _source_material_colors(source: str) -> dict[str, tuple[float, float, float, float]]:
    """Read authored constant surface colors from a USD material graph."""

    from pxr import Usd, UsdShade

    stage = Usd.Stage.Open(source)
    if stage is None:
        raise RuntimeError("Isaac material source could not be opened")
    colors: dict[str, tuple[float, float, float, float]] = {}
    for prim in stage.Traverse():
        if not prim.IsA(UsdShade.Material):
            continue
        candidates: dict[str, tuple[float, float, float, float]] = {}
        for descendant in Usd.PrimRange(prim):
            if not descendant.IsA(UsdShade.Shader):
                continue
            for shader_input in UsdShade.Shader(descendant).GetInputs():
                name = str(shader_input.GetBaseName()).lower().replace("-", "_")
                normalized = name.replace("_", "")
                if name not in _COLOR_INPUTS and normalized not in _COLOR_INPUTS:
                    continue
                color = _finite_color(shader_input.Get())
                if color is not None:
                    candidates[name] = (*color[:3], 1.0)
        for preferred in _COLOR_INPUTS:
            color = candidates.get(preferred) or candidates.get(preferred.replace("_", ""))
            if color is not None:
                colors[str(prim.GetName())] = color
                break
    return colors


def apply_material_colors(
    payload: bytes,
    colors: Mapping[str, tuple[float, float, float, float]],
) -> tuple[bytes, int]:
    """Restore constant USD colors omitted by Isaac's GLB converter."""

    document, remainder = read_glb_document(payload)
    materials = document.get("materials")
    if not isinstance(materials, list):
        return payload, 0
    changed = 0
    for material in materials:
        if not isinstance(material, dict):
            continue
        name = material.get("name")
        color = colors.get(name) if isinstance(name, str) else None
        if color is None:
            continue
        pbr = material.setdefault("pbrMetallicRoughness", {})
        if not isinstance(pbr, dict) or "baseColorTexture" in pbr:
            continue
        current = pbr.get("baseColorFactor", [1.0, 1.0, 1.0, 1.0])
        if current not in ([1.0, 1.0, 1.0, 1.0], [1, 1, 1, 1]):
            continue
        pbr["baseColorFactor"] = list(color)
        changed += 1
    return (write_glb_document(document, remainder), changed) if changed else (payload, 0)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--environment-path", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--headless", action="store_true")
    args, _unknown = parser.parse_known_args()
    try:
        environment_path = validate_relative_usd_asset_path(args.environment_path)
    except ValueError as error:
        parser.error(str(error))
    if args.output.suffix.lower() != ".glb":
        parser.error("output must use the .glb extension")
    args.output.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    if args.output.exists():
        parser.error("output already exists")

    from isaacsim import SimulationApp

    simulation_app = SimulationApp({"headless": args.headless})
    exit_code = 0
    try:
        from isaacsim.storage.native import get_assets_root_path

        asset_root = get_assets_root_path()
        if not asset_root:
            raise RuntimeError("Isaac assets root is unavailable")
        asset_url = f"{asset_root.rstrip('/')}/{environment_path}"
        asyncio.get_event_loop().run_until_complete(_convert(asset_url, args.output))
        restored_payload, restored_materials = apply_material_colors(
            args.output.read_bytes(),
            _source_material_colors(asset_url),
        )
        if restored_materials:
            args.output.write_bytes(restored_payload)
        size = args.output.stat().st_size
        if not math.isfinite(float(size)) or size <= 20:
            raise RuntimeError("Isaac asset conversion produced an invalid GLB")
        result = {
            "bytes": size,
            "environment_path": environment_path,
            "output": str(args.output),
            "restored_materials": restored_materials,
        }
        print(json.dumps(result, indent=2, sort_keys=True))
        return 0
    except BaseException:
        exit_code = 1
        traceback.print_exc()
        raise
    finally:
        simulation_app.close(exit_code=exit_code)


if __name__ == "__main__":
    raise SystemExit(main())
