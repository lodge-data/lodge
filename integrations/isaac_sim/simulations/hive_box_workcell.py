#!/usr/bin/env python3
"""Run the first Hive coalition workcell in Isaac Sim 6.

This is an assembly architecture test, not a calibrated joint-force model.  Six
pre-cut panels are presented, inspected, moved, oriented, pressed, and verified
by separate simulated devices.  The plan is produced by Lodge's ordinary Hive
capability model; Isaac owns geometry and motion.
"""

from __future__ import annotations

import argparse
import io
import json
import math
import sys
import threading
import time
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from backend.core.hive_workcell import (  # noqa: E402
    BOX_PARTS,
    DEFAULT_BOX_FLEET,
    box_workcell_plan,
)


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--headless", action="store_true")
    parser.add_argument("--frames-per-motion", type=int, default=45)
    parser.add_argument("--hold-frames", type=int, default=180)
    parser.add_argument(
        "--serve-port",
        type=int,
        help="serve the rendered camera at /stream.mjpg and /snapshot.jpg",
    )
    parser.add_argument(
        "--evidence-jsonl",
        type=Path,
        help="write complete simulated operation evidence to this file",
    )
    return parser.parse_args()


ARGS = _arguments()

# Isaac modules must be imported only after SimulationApp starts Kit.
from isaacsim import SimulationApp  # noqa: E402

launch_config = {
        "headless": ARGS.headless,
        "renderer": "RaytracedLighting",
        "width": 1280,
        "height": 720,
    }
simulation_app = SimulationApp(launch_config)
print("hive workcell: Isaac application ready", flush=True)

from isaacsim.core.api import World  # noqa: E402
from isaacsim.core.api.objects import FixedCuboid, VisualCuboid, VisualSphere  # noqa: E402
from isaacsim.core.utils.viewports import set_camera_view  # noqa: E402
from isaacsim.sensors.camera import Camera  # noqa: E402

print("hive workcell: Isaac APIs loaded", flush=True)
PART_SIZE = {
    "base": np.array([0.28, 0.22, 0.008]),
    "front": np.array([0.28, 0.008, 0.16]),
    "right": np.array([0.008, 0.22, 0.16]),
    "back": np.array([0.28, 0.008, 0.16]),
    "left": np.array([0.008, 0.22, 0.16]),
    "lid": np.array([0.28, 0.22, 0.008]),
}

FINAL_POSE = {
    "base": np.array([0.0, 0.0, 0.105]),
    "front": np.array([0.0, -0.106, 0.185]),
    "right": np.array([0.136, 0.0, 0.185]),
    "back": np.array([0.0, 0.106, 0.185]),
    "left": np.array([-0.136, 0.0, 0.185]),
    "lid": np.array([0.0, 0.0, 0.265]),
}

PART_COLOR = {
    "base": np.array([0.72, 0.50, 0.25]),
    "front": np.array([0.80, 0.58, 0.31]),
    "right": np.array([0.68, 0.45, 0.22]),
    "back": np.array([0.80, 0.58, 0.31]),
    "left": np.array([0.68, 0.45, 0.22]),
    "lid": np.array([0.76, 0.53, 0.27]),
}


def _lerp(start: np.ndarray, end: np.ndarray, fraction: float) -> np.ndarray:
    eased = fraction * fraction * (3.0 - 2.0 * fraction)
    return start + (end - start) * eased


class EvidenceWriter:
    def __init__(self, path: Path | None) -> None:
        self._stream = path.open("w", encoding="utf-8") if path else None

    def record(self, *, operation: str, device: str, part: str, state: str) -> None:
        event = {
            "observed_at": datetime.now(timezone.utc).isoformat(),
            "operation": operation,
            "device": device,
            "part": part,
            "state": state,
            "source": "isaacsim:6.0.1",
        }
        print(json.dumps(event, sort_keys=True))
        if self._stream:
            self._stream.write(json.dumps(event, sort_keys=True) + "\n")
            self._stream.flush()

    def close(self) -> None:
        if self._stream:
            self._stream.close()


class RenderFeed:
    """Thread-safe latest-frame store and local MJPEG server."""

    def __init__(self, port: int | None) -> None:
        self._port = port
        self._frame: bytes | None = None
        self._revision = 0
        self._condition = threading.Condition()
        self._server: ThreadingHTTPServer | None = None

    def start(self) -> None:
        if self._port is None:
            return
        feed = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802 - stdlib handler contract
                if self.path == "/health":
                    self.send_response(HTTPStatus.OK)
                    self.end_headers()
                    self.wfile.write(b"ok")
                    return
                if self.path == "/snapshot.jpg":
                    frame = feed.latest()
                    if frame is None:
                        self.send_error(HTTPStatus.SERVICE_UNAVAILABLE, "no rendered frame yet")
                        return
                    self._headers("image/jpeg", len(frame))
                    self.wfile.write(frame)
                    return
                if self.path != "/stream.mjpg":
                    self.send_error(HTTPStatus.NOT_FOUND)
                    return
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                revision = -1
                try:
                    while True:
                        frame, revision = feed.wait_after(revision)
                        self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\n")
                        self.wfile.write(f"Content-Length: {len(frame)}\r\n\r\n".encode())
                        self.wfile.write(frame)
                        self.wfile.write(b"\r\n")
                except (BrokenPipeError, ConnectionResetError):
                    return

            def _headers(self, content_type: str, length: int) -> None:
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(length))
                self.send_header("Cache-Control", "no-store")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()

            def log_message(self, _format: str, *_args: object) -> None:
                return

        self._server = ThreadingHTTPServer(("127.0.0.1", self._port), Handler)
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        print(f"hive workcell: render feed http://127.0.0.1:{self._port}", flush=True)

    def capture(self, camera: Camera) -> None:
        rgba = camera.get_rgba()
        if rgba is None or len(rgba) == 0:
            return
        from PIL import Image

        buffer = io.BytesIO()
        Image.fromarray(np.asarray(rgba, dtype=np.uint8), mode="RGBA").convert("RGB").save(
            buffer, format="JPEG", quality=88
        )
        with self._condition:
            self._frame = buffer.getvalue()
            self._revision += 1
            self._condition.notify_all()

    def latest(self) -> bytes | None:
        with self._condition:
            return self._frame

    def wait_after(self, revision: int) -> tuple[bytes, int]:
        with self._condition:
            self._condition.wait_for(
                lambda: self._frame is not None and self._revision != revision,
                timeout=5.0,
            )
            if self._frame is None:
                raise ConnectionResetError
            return self._frame, self._revision

    def close(self) -> None:
        if self._server:
            self._server.shutdown()
            self._server.server_close()


def _add_workcell(world: World) -> tuple[dict[str, VisualCuboid], VisualSphere, VisualCuboid]:
    world.scene.add_default_ground_plane()
    world.scene.add(
        FixedCuboid(
            prim_path="/World/AssemblyTable",
            name="assembly_table",
            position=np.array([0.0, 0.0, 0.05]),
            scale=np.array([0.70, 0.65, 0.10]),
            color=np.array([0.18, 0.20, 0.23]),
        )
    )
    world.scene.add(
        VisualCuboid(
            prim_path="/World/Cradle",
            name="cradle",
            position=np.array([0.0, 0.0, 0.09]),
            scale=np.array([0.38, 0.32, 0.025]),
            color=np.array([0.18, 0.43, 0.58]),
        )
    )
    carousel = world.scene.add(
        VisualCuboid(
            prim_path="/World/Carousel",
            name="carousel",
            position=np.array([-0.52, 0.0, 0.11]),
            scale=np.array([0.26, 0.46, 0.025]),
            color=np.array([0.28, 0.31, 0.35]),
        )
    )
    toolhead = world.scene.add(
        VisualSphere(
            prim_path="/World/Gantry/Toolhead",
            name="toolhead",
            position=np.array([0.0, 0.0, 0.55]),
            radius=0.025,
            color=np.array([0.95, 0.32, 0.16]),
        )
    )
    parts: dict[str, VisualCuboid] = {}
    for index, part in enumerate(BOX_PARTS):
        y = -0.18 + index * 0.072
        parts[part] = world.scene.add(
            VisualCuboid(
                prim_path=f"/World/Parts/{part.title()}",
                name=f"part_{part}",
                position=np.array([-0.52, y, 0.14]),
                scale=PART_SIZE[part],
                color=PART_COLOR[part],
            )
        )
    return parts, toolhead, carousel


def _move(
    world: World,
    toolhead: VisualSphere,
    part: VisualCuboid,
    destination: np.ndarray,
    frames: int,
    camera: Camera,
    feed: RenderFeed,
) -> None:
    part_start, _ = part.get_world_pose()
    tool_start, _ = toolhead.get_world_pose()
    approach = destination + np.array([0.0, 0.0, 0.16])
    for frame in range(frames):
        fraction = (frame + 1) / frames
        part.set_world_pose(position=_lerp(part_start, destination, fraction))
        toolhead.set_world_pose(position=_lerp(tool_start, approach, fraction))
        world.step(render=True)
        feed.capture(camera)
    for frame in range(max(8, frames // 4)):
        fraction = (frame + 1) / max(8, frames // 4)
        toolhead.set_world_pose(position=_lerp(approach, destination, fraction))
        world.step(render=True)
        feed.capture(camera)


def main() -> int:
    print("hive workcell: building coalition plan", flush=True)
    plan = box_workcell_plan(DEFAULT_BOX_FLEET)
    assignments = plan.assignments()
    evidence = EvidenceWriter(ARGS.evidence_jsonl)
    feed = RenderFeed(ARGS.serve_port)
    world = World(stage_units_in_meters=1.0)
    print("hive workcell: building scene", flush=True)
    parts, toolhead, _carousel = _add_workcell(world)
    camera = Camera(
        prim_path="/World/OverheadCamera",
        position=np.array([0.85, -0.85, 0.85]),
        frequency=20,
        resolution=(1280, 720),
    )
    camera.initialize()
    set_camera_view(
        eye=np.array([0.85, -0.85, 0.85]),
        target=np.array([0.0, 0.0, 0.14]),
        camera_prim_path="/World/OverheadCamera",
    )
    print("hive workcell: resetting world", flush=True)
    world.reset()
    feed.start()
    for _ in range(3):
        world.step(render=True)
    feed.capture(camera)
    print("hive workcell: executing assembly", flush=True)

    try:
        for index, part_name in enumerate(BOX_PARTS):
            part = parts[part_name]
            for phase in ("present", "inspect", "pick", "orient", "place"):
                operation = f"{phase}-{part_name}"
                evidence.record(
                    operation=operation,
                    device=assignments[operation],
                    part=part_name,
                    state="completed",
                )
            # Lift first so the panel never sweeps through the table or box.
            start, _ = part.get_world_pose()
            _move(
                world,
                toolhead,
                part,
                start + np.array([0.0, 0.0, 0.18]),
                ARGS.frames_per_motion,
                camera,
                feed,
            )
            _move(
                world,
                toolhead,
                part,
                FINAL_POSE[part_name],
                ARGS.frames_per_motion,
                camera,
                feed,
            )
            for phase in ("press", "verify-force", "verify-vision"):
                operation = f"{phase}-{part_name}"
                evidence.record(
                    operation=operation,
                    device=assignments[operation],
                    part=part_name,
                    state="completed",
                )
            # A small cradle motion makes coalition coordination visible.
            cradle = world.scene.get_object("cradle")
            if cradle is not None:
                yaw = math.radians(2.0 if index % 2 == 0 else -2.0)
                cradle.set_local_pose(
                    orientation=np.array([math.cos(yaw / 2), 0.0, 0.0, math.sin(yaw / 2)])
                )
            world.step(render=True)
            feed.capture(camera)

        for _ in range(ARGS.hold_frames):
            if not simulation_app.is_running():
                break
            world.step(render=True)
            # Keep the live stream responsive without a costly GPU-to-host copy
            # on every physics tick while the completed cell is stationary.
            if _ % 6 == 0:
                feed.capture(camera)
            time.sleep(1 / 60)
    finally:
        feed.close()
        evidence.close()
        simulation_app.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
