#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# dependencies = [
#   "moderngl>=5.12,<6",
#   "numpy>=1.26,<3",
#   "pillow>=11,<13",
#   "trimesh>=4.10,<5",
# ]
# ///
"""Render reconstructed entity GLBs from the observed scan's camera poses."""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Any

import moderngl
import numpy as np
import trimesh
from PIL import Image, ImageDraw


def _perspective(yfov: float, aspect: float, near: float, far: float) -> np.ndarray:
    focal = 1.0 / math.tan(yfov / 2)
    return np.array(
        [
            [focal / aspect, 0.0, 0.0, 0.0],
            [0.0, focal, 0.0, 0.0],
            [0.0, 0.0, (far + near) / (near - far), 2 * far * near / (near - far)],
            [0.0, 0.0, -1.0, 0.0],
        ],
        dtype=np.float32,
    )


def _transform(position: list[float], orientation: list[float]) -> np.ndarray:
    yaw = math.radians(float(orientation[2]))
    matrix = np.array(
        [
            [math.cos(yaw), -math.sin(yaw), 0.0, position[0]],
            [math.sin(yaw), math.cos(yaw), 0.0, position[1]],
            [0.0, 0.0, 1.0, position[2]],
            [0.0, 0.0, 0.0, 1.0],
        ]
    )
    return matrix


def _vertices(cad_dir: Path, manifest: dict[str, Any]) -> np.ndarray:
    blocks: list[np.ndarray] = []
    for entity in manifest["entities"]:
        scene = trimesh.load(cad_dir / entity["geometry_path"], force="scene")
        transform = _transform(entity["position_m"], entity["orientation_degrees"])
        for mesh in scene.dump():
            mesh.apply_transform(transform)
            triangles = mesh.triangles.reshape((-1, 3))
            normals = np.repeat(mesh.face_normals, 3, axis=0)
            face_colors = np.asarray(mesh.visual.face_colors, dtype=np.float32) / 255
            colors = np.repeat(face_colors[:, :3], 3, axis=0)
            blocks.append(np.column_stack((triangles, normals, colors)).astype("f4"))
    if not blocks:
        raise ValueError("CAD manifest contains no renderable geometry")
    return np.concatenate(blocks)


def render(cad_dir: Path, trace_manifest_path: Path, output: Path) -> dict[str, Any]:
    cad_manifest = json.loads((cad_dir / "cad-manifest.json").read_text())
    trace_manifest = json.loads(trace_manifest_path.read_text())
    cameras = [
        camera for camera in trace_manifest["source_views"] if camera.get("mode") == "interior"
    ]
    vertices = _vertices(cad_dir, cad_manifest)
    context = moderngl.create_standalone_context(backend="egl")
    context.enable(moderngl.DEPTH_TEST)
    color_texture = context.texture((1024, 768), 4, dtype="f1")
    depth = context.depth_renderbuffer((1024, 768))
    framebuffer = context.framebuffer([color_texture], depth)
    program = context.program(
        vertex_shader="""
            #version 330
            uniform mat4 mvp;
            in vec3 in_position;
            in vec3 in_normal;
            in vec3 in_color;
            out vec3 normal;
            out vec3 color;
            void main() {
                gl_Position = mvp * vec4(in_position, 1.0);
                normal = in_normal;
                color = in_color;
            }
        """,
        fragment_shader="""
            #version 330
            in vec3 normal;
            in vec3 color;
            out vec4 output_color;
            void main() {
                vec3 sun = normalize(vec3(-0.4, -0.6, 1.0));
                float light = 0.58 + 0.42 * abs(dot(normalize(normal), sun));
                output_color = vec4(color * light, 1.0);
            }
        """,
    )
    vertex_buffer = context.buffer(vertices.tobytes())
    vertex_array = context.vertex_array(
        program,
        [(vertex_buffer, "3f 3f 3f", "in_position", "in_normal", "in_color")],
    )
    images: list[Image.Image] = []
    for index, camera in enumerate(cameras):
        pose = np.asarray(camera["camera_pose"])
        projection = _perspective(math.radians(float(camera["yfov_degrees"])), 4 / 3, 0.05, 30.0)
        program["mvp"].write((projection @ np.linalg.inv(pose)).astype("f4").T.tobytes())
        framebuffer.use()
        framebuffer.clear(0.12, 0.15, 0.2, 1.0, depth=1.0)
        vertex_array.render(mode=moderngl.TRIANGLES)
        pixels = np.frombuffer(framebuffer.read(components=3), dtype=np.uint8)
        image = Image.fromarray(np.flipud(pixels.reshape((768, 1024, 3))))
        image.save(output.parent / f"cad-view-{index:02d}.png")
        images.append(image)
    sheet = Image.new("RGB", (2048, math.ceil(len(images) / 4) * 384), "#1f2937")
    draw = ImageDraw.Draw(sheet)
    for index, image in enumerate(images):
        left = (index % 4) * 512
        top = (index // 4) * 384
        sheet.paste(image.resize((512, 384)), (left, top))
        draw.text((left + 8, top + 8), f"CAD view {index + 8}", fill="white")
    sheet.save(output)
    return {
        "output": str(output),
        "entities": len(cad_manifest["entities"]),
        "triangles": len(vertices) // 3,
        "views": len(images),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cad_dir", type=Path)
    parser.add_argument("trace_manifest", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    print(json.dumps(render(args.cad_dir, args.trace_manifest, args.output), indent=2))


if __name__ == "__main__":
    main()
