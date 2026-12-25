"""Headless evidence-view rendering for spatial scan tracing."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import moderngl
import numpy as np
import trimesh
from PIL import Image, ImageDraw


def _camera_pose(eye: np.ndarray, target: np.ndarray) -> np.ndarray:
    forward = target - eye
    forward /= np.linalg.norm(forward)
    right = np.cross(forward, np.array([0.0, 0.0, 1.0]))
    right /= np.linalg.norm(right)
    up = np.cross(right, forward)
    pose = np.eye(4)
    pose[:3, :3] = np.column_stack((right, up, -forward))
    pose[:3, 3] = eye
    return pose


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


def _texture(mesh: trimesh.Trimesh) -> tuple[bytes, tuple[int, int]]:
    material = getattr(mesh.visual, "material", None)
    image = getattr(material, "image", None)
    if image is None:
        image = getattr(material, "baseColorTexture", None)
    if image is None:
        image = Image.new("RGB", (1, 1), (180, 190, 200))
    image = image.convert("RGB").transpose(Image.Transpose.FLIP_TOP_BOTTOM)
    return image.tobytes(), image.size


def render_source_views(
    mesh: trimesh.Trimesh,
    *,
    output_dir: Path,
    target: np.ndarray,
) -> list[dict[str, Any]]:
    """Render source RGB and exact triangle-ID views using EGL."""
    context = moderngl.create_standalone_context(backend="egl")
    context.enable(moderngl.DEPTH_TEST)
    color_texture = context.texture((1024, 768), components=4, dtype="f1")
    face_texture = context.texture((1024, 768), components=4, dtype="f1")
    depth = context.depth_renderbuffer((1024, 768))
    color_framebuffer = context.framebuffer([color_texture], depth)
    face_framebuffer = context.framebuffer([face_texture], depth)

    vertices = np.asarray(mesh.vertices, dtype="f4")
    normals = np.asarray(mesh.vertex_normals, dtype="f4")
    visual_uv = getattr(mesh.visual, "uv", None)
    uv = (
        np.zeros((len(vertices), 2), dtype="f4")
        if visual_uv is None
        else np.asarray(visual_uv, dtype="f4")
    )
    attributes = np.column_stack((vertices, normals, uv)).astype("f4")
    vertex_buffer = context.buffer(attributes.tobytes())
    position_buffer = context.buffer(vertices.tobytes())
    index_buffer = context.buffer(np.asarray(mesh.faces, dtype="u4").tobytes())

    color_program = context.program(
        vertex_shader="""
            #version 330
            uniform mat4 mvp;
            in vec3 in_position;
            in vec3 in_normal;
            in vec2 in_uv;
            out vec3 normal;
            out vec2 uv;
            void main() {
                gl_Position = mvp * vec4(in_position, 1.0);
                normal = in_normal;
                uv = in_uv;
            }
        """,
        fragment_shader="""
            #version 330
            uniform sampler2D source_texture;
            in vec3 normal;
            in vec2 uv;
            out vec4 color;
            void main() {
                float light = 0.72 + 0.28 * abs(normalize(normal).z);
                color = vec4(texture(source_texture, uv).rgb * light, 1.0);
            }
        """,
    )
    face_program = context.program(
        vertex_shader="""
            #version 330
            uniform mat4 mvp;
            in vec3 in_position;
            void main() { gl_Position = mvp * vec4(in_position, 1.0); }
        """,
        fragment_shader="""
            #version 330
            out vec4 color;
            void main() {
                uint identifier = uint(gl_PrimitiveID + 1);
                color = vec4(
                    float(identifier & 255u) / 255.0,
                    float((identifier >> 8u) & 255u) / 255.0,
                    float((identifier >> 16u) & 255u) / 255.0,
                    1.0
                );
            }
        """,
    )
    color_array = context.vertex_array(
        color_program,
        [(vertex_buffer, "3f 3f 2f", "in_position", "in_normal", "in_uv")],
        index_buffer=index_buffer,
        index_element_size=4,
    )
    face_array = context.vertex_array(
        face_program,
        [(position_buffer, "3f", "in_position")],
        index_buffer=index_buffer,
        index_element_size=4,
    )
    texture_bytes, texture_size = _texture(mesh)
    source_texture = context.texture(texture_size, 3, texture_bytes)
    source_texture.build_mipmaps()
    source_texture.use(0)
    color_program["source_texture"].value = 0

    radius = max(float(np.max(mesh.extents[:2]) * 0.62), 5.0)
    records: list[dict[str, Any]] = []
    images: list[Image.Image] = []
    cameras: list[tuple[str, np.ndarray, np.ndarray, float]] = []
    for angle_degrees in range(0, 360, 45):
        angle = math.radians(angle_degrees)
        eye = target + np.array([radius * math.cos(angle), radius * math.sin(angle), 3.6])
        cameras.append(("orbit", eye, target, 54.0))
    interior_eye = target + np.array([0.0, 0.0, 0.25])
    for angle_degrees in range(0, 360, 45):
        angle = math.radians(angle_degrees)
        view_target = interior_eye + np.array([4.0 * math.cos(angle), 4.0 * math.sin(angle), -0.1])
        cameras.append(("interior", interior_eye, view_target, 72.0))

    for index, (mode, eye, view_target, yfov_degrees) in enumerate(cameras):
        projection = _perspective(math.radians(yfov_degrees), 4 / 3, 0.05, radius * 4)
        pose = _camera_pose(eye, view_target)
        matrix_bytes = (projection @ np.linalg.inv(pose)).astype("f4").T.tobytes()
        color_program["mvp"].write(matrix_bytes)
        face_program["mvp"].write(matrix_bytes)

        color_framebuffer.use()
        color_framebuffer.clear(0.12, 0.15, 0.2, 1.0, depth=1.0)
        color_array.render()
        color = np.frombuffer(color_framebuffer.read(components=3), dtype=np.uint8)
        color = np.flipud(color.reshape((768, 1024, 3)))

        face_framebuffer.use()
        face_framebuffer.clear(0.0, 0.0, 0.0, 0.0, depth=1.0)
        face_array.render()
        face_ids = np.frombuffer(face_framebuffer.read(components=3), dtype=np.uint8)
        face_ids = np.flipud(face_ids.reshape((768, 1024, 3)))

        filename = f"source-view-{index:02d}.png"
        face_filename = f"source-view-{index:02d}-faces.png"
        image = Image.fromarray(color)
        image.save(output_dir / filename)
        Image.fromarray(face_ids).save(output_dir / face_filename)
        images.append(image.copy())
        records.append(
            {
                "path": filename,
                "face_id_path": face_filename,
                "width": 1024,
                "height": 768,
                "mode": mode,
                "yfov_degrees": yfov_degrees,
                "eye_m": eye.tolist(),
                "target_m": view_target.tolist(),
                "camera_pose": pose.tolist(),
                "visible_pixels": int(np.count_nonzero(np.any(face_ids != 0, axis=2))),
            }
        )

    rows = math.ceil(len(images) / 4)
    sheet = Image.new("RGB", (2048, rows * 384), "#1f2937")
    draw = ImageDraw.Draw(sheet)
    for index, image in enumerate(images):
        thumbnail = image.resize((512, 384))
        left = (index % 4) * 512
        top = (index // 4) * 384
        sheet.paste(thumbnail, (left, top))
        draw.text((left + 8, top + 8), f"view {index}", fill="white")
    sheet.save(output_dir / "source-view-contact-sheet.png")
    return records
