"""Camera control and frame capture in RTX real-time mode. Isaac only."""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import omni.replicator.core as rep
from PIL import Image
from pxr import Gf, UsdGeom

from scene.usd_build import PLANT_TWIN
from scene.usd_util import look_at_matrix

sys.path.insert(0, str(PLANT_TWIN))
import capture as film_capture  # noqa: E402  (plant-twin: loading wait, warm-up, RTX settings)

APERTURE_MM = 36.0


class FrameGrabber:
    def __init__(self, app, ctx, handles, width: int, height: int, mode: str, subframes: int):
        import carb

        self.app, self.ctx, self.w, self.h, self.subframes = app, ctx, width, height, subframes
        film_capture.wait_loaded(app, ctx)
        film_capture.apply_rtx(carb.settings.get_settings(), mode, subframes, 6.0)
        self.cam = UsdGeom.Camera(handles.cameras["Live"])
        self.cam.GetHorizontalApertureAttr().Set(APERTURE_MM)
        self.cam.GetVerticalApertureAttr().Set(APERTURE_MM * height / width)
        self.xf_op = self.cam.GetPrim().GetAttribute("xformOp:transform")
        self.rp = rep.create.render_product("/World/Cameras/Live", (width, height))
        self.rgb = rep.AnnotatorRegistry.get_annotator("rgb")
        self.rgb.attach(self.rp)
        rep.orchestrator.set_capture_on_play(False)

    def place(self, eye, target, focal_mm: float) -> None:
        self.xf_op.Set(look_at_matrix(eye, target))
        self.cam.GetFocalLengthAttr().Set(float(focal_mm))

    def warm(self) -> int:
        return film_capture.warm_render(rep, self.rgb, self.subframes)

    def grab(self) -> Image.Image:
        rep.orchestrator.step(rt_subframes=self.subframes, delta_time=0.0, pause_timeline=True)
        px = np.asarray(self.rgb.get_data())
        if px.size == 0:
            raise RuntimeError("renderer returned an empty frame")
        return Image.fromarray(px[..., :3].astype(np.uint8))

    def save(self, image: Image.Image, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        image.save(path)


_ = Gf  # kept for callers composing camera matrices
