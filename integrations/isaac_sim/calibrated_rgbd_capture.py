"""Capture calibrated RGB and radial depth from an active Isaac stage."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

DEFAULT_RESOLUTION = (1280, 960)
DEFAULT_FOCAL_LENGTH_MM = 24.0
DEFAULT_HORIZONTAL_APERTURE_MM = 20.955


@dataclass(frozen=True)
class CameraView:
    key: str
    position_m: tuple[float, float, float]
    look_at_m: tuple[float, float, float]


def _intrinsics(
    resolution: tuple[int, int],
    focal_length_mm: float,
    horizontal_aperture_mm: float,
) -> dict[str, Any]:
    focal_pixels = focal_length_mm / horizontal_aperture_mm * resolution[0]
    return {
        "model": "pinhole",
        "resolution_px": list(resolution),
        "focal_length_mm": focal_length_mm,
        "horizontal_aperture_mm": horizontal_aperture_mm,
        "fx_px": focal_pixels,
        "fy_px": focal_pixels,
        "cx_px": resolution[0] / 2,
        "cy_px": resolution[1] / 2,
        "clipping_range_m": [0.05, 1000.0],
    }


def capture_views(
    output_dir: Path,
    views: Sequence[CameraView],
    *,
    resolution: tuple[int, int] = DEFAULT_RESOLUTION,
    focal_length_mm: float = DEFAULT_FOCAL_LENGTH_MM,
    horizontal_aperture_mm: float = DEFAULT_HORIZONTAL_APERTURE_MM,
) -> dict[str, Any]:
    if not views or len({view.key for view in views}) != len(views):
        raise ValueError("camera views must be non-empty and uniquely named")
    if min(resolution) < 64 or max(resolution) > 8192:
        raise ValueError("capture resolution must be between 64 and 8192 pixels")

    import numpy as np
    import omni.replicator.core as rep
    import omni.timeline
    from omni.replicator.core.functional import write_image

    sensor_root = output_dir / "sensors"
    evaluator_root = output_dir / "evaluator"
    sensor_root.mkdir(mode=0o700)
    evaluator_root.mkdir(mode=0o700)
    captures = []
    surfaces = []
    for view in views:
        sensor_dir = sensor_root / view.key
        evaluator_dir = evaluator_root / view.key
        sensor_dir.mkdir(mode=0o700)
        evaluator_dir.mkdir(mode=0o700)
        camera = rep.functional.create.camera(
            position=view.position_m,
            look_at=view.look_at_m,
            parent="/World",
            name=f"Camera_{view.key}",
            focal_length=focal_length_mm,
            horizontal_aperture=horizontal_aperture_mm,
            clipping_range=(0.05, 1000.0),
        )
        render_product = rep.create.render_product(camera, resolution)
        rgb = rep.AnnotatorRegistry.get_annotator("rgb")
        depth = rep.AnnotatorRegistry.get_annotator("distance_to_camera")
        semantics = rep.AnnotatorRegistry.get_annotator(
            "semantic_segmentation", init_params={"colorize": True}
        )
        instances = rep.AnnotatorRegistry.get_annotator(
            "instance_id_segmentation", init_params={"colorize": False}
        )
        for annotator in (rgb, depth, semantics, instances):
            annotator.attach(render_product)
        surfaces.append(
            (
                view,
                sensor_dir,
                evaluator_dir,
                render_product,
                rgb,
                depth,
                semantics,
                instances,
            )
        )

    rep.orchestrator.set_capture_on_play(False)
    rep.orchestrator.step(rt_subframes=8, delta_time=0.0, pause_timeline=False)
    omni.timeline.get_timeline_interface().pause()
    intrinsics = _intrinsics(resolution, focal_length_mm, horizontal_aperture_mm)
    for (
        view,
        sensor_dir,
        evaluator_dir,
        render_product,
        rgb,
        depth,
        semantics,
        instances,
    ) in surfaces:
        write_image(path=str(sensor_dir / "rgb_0000.png"), data=rgb.get_data())
        np.save(sensor_dir / "distance_to_camera_0000.npy", depth.get_data())
        semantic_data = semantics.get_data()
        write_image(
            path=str(evaluator_dir / "semantic_segmentation_0000.png"),
            data=semantic_data["data"],
        )
        (evaluator_dir / "semantic_segmentation_labels_0000.json").write_text(
            json.dumps(semantic_data["info"]["idToLabels"], sort_keys=True),
            encoding="utf-8",
        )
        instance_data = instances.get_data()
        np.save(evaluator_dir / "instance_id_segmentation_0000.npy", instance_data["data"])
        (evaluator_dir / "instance_id_segmentation_labels_0000.json").write_text(
            json.dumps(instance_data["info"]["idToLabels"], sort_keys=True),
            encoding="utf-8",
        )
        for annotator in (rgb, depth, semantics, instances):
            annotator.detach()
        render_product.destroy()
        captures.append(
            {
                "camera_id": view.key,
                "frame_id": "benchmark_world",
                "observed_at": datetime.now(timezone.utc).isoformat(),
                "position_m": list(view.position_m),
                "look_at_m": list(view.look_at_m),
                "intrinsics": intrinsics,
                "rgb_path": f"sensors/{view.key}/rgb_0000.png",
                "depth_path": f"sensors/{view.key}/distance_to_camera_0000.npy",
            }
        )
    return {
        "packet_version": "benchmark.sensor-packet.v1",
        "frame_id": "benchmark_world",
        "captures": captures,
    }
