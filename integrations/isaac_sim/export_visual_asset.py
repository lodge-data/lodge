#!/usr/bin/env python3
"""Export one Isaac USD asset as a self-contained GLB for governed Spatial use."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import struct
import traceback
from pathlib import Path
from typing import Any


async def _convert(source: str, destination: Path) -> None:
    import omni.kit.asset_converter as asset_converter

    context = asset_converter.AssetConverterContext()
    context.ignore_materials = False
    context.ignore_animations = False
    context.embed_mdl_in_usd = False
    converter = asset_converter.get_instance()
    task = converter.create_converter_task(
        source,
        str(destination),
        None,
        context,
    )
    if not await task.wait_until_finished():
        detail = task.get_error_message() if hasattr(task, "get_error_message") else ""
        raise RuntimeError(f"Isaac visual-asset conversion failed: {detail}".rstrip())


def _validate_glb(path: Path) -> dict[str, Any]:
    data = path.read_bytes()
    if len(data) < 20 or data[:4] != b"glTF":
        raise ValueError("Isaac visual-asset output is not GLB")
    version, declared_size = struct.unpack_from("<II", data, 4)
    if version != 2 or declared_size != len(data):
        raise ValueError("Isaac visual-asset GLB header is invalid")
    return {
        "schema": "lodge.isaac-visual-asset.v1",
        "source": path.name,
        "size_bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-usd", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--headless", action="store_true")
    args, _unknown = parser.parse_known_args()
    if args.output.suffix.lower() != ".glb":
        raise ValueError("Isaac visual-asset output must use the .glb suffix")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    if args.output.exists():
        raise ValueError("Isaac visual-asset output already exists")

    from isaacsim import SimulationApp

    simulation_app = SimulationApp({"headless": args.headless})
    exit_code = 0
    try:
        asyncio.get_event_loop().run_until_complete(
            _convert(args.source_usd, args.output.resolve())
        )
        manifest = _validate_glb(args.output)
        manifest["source"] = args.source_usd
        print(json.dumps(manifest, sort_keys=True), flush=True)
    except Exception:
        exit_code = 1
        traceback.print_exc()
        args.output.unlink(missing_ok=True)
        raise
    finally:
        simulation_app.close(exit_code=exit_code)


if __name__ == "__main__":
    main()
