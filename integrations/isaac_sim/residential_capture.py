"""Sensor and evaluator capture for the residential discovery benchmark."""

from __future__ import annotations

from pathlib import Path
from typing import Any

try:
    from .calibrated_rgbd_capture import CameraView
    from .calibrated_rgbd_capture import capture_views as capture_calibrated_views
except ImportError:
    from calibrated_rgbd_capture import CameraView
    from calibrated_rgbd_capture import capture_views as capture_calibrated_views

RESOLUTION = (1280, 960)
FOCAL_LENGTH_MM = 24.0
HORIZONTAL_APERTURE_MM = 20.955


CAMERA_VIEWS = (
    CameraView("overview", (0.0, 5.8, 4.2), (0.0, -0.5, 0.8)),
    CameraView("left_oblique", (-2.6, 3.8, 2.2), (-0.6, -1.0, 0.8)),
    CameraView("right_oblique", (2.6, 3.8, 2.2), (0.4, -1.0, 0.8)),
    CameraView("island_close", (1.8, 2.0, 1.7), (0.35, 0.0, 0.85)),
)


def capture_views(output_dir: Path) -> dict[str, Any]:
    return capture_calibrated_views(
        output_dir,
        CAMERA_VIEWS,
        resolution=RESOLUTION,
        focal_length_mm=FOCAL_LENGTH_MM,
        horizontal_aperture_mm=HORIZONTAL_APERTURE_MM,
    )
