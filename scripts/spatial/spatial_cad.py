"""Small, explicit CAD vocabulary for evidence-backed spatial reconstruction."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import cadquery as cq
import numpy as np

Color = tuple[int, int, int, int]

WHITE: Color = (222, 218, 207, 255)
WHITE_RECESS: Color = (198, 195, 186, 255)
STONE: Color = (232, 229, 220, 255)
STEEL: Color = (148, 154, 156, 255)
DARK_STEEL: Color = (58, 62, 63, 255)
GOLD: Color = (177, 143, 77, 255)
WOOD: Color = (116, 67, 36, 255)
WALL: Color = (218, 211, 196, 255)
FLOOR: Color = (164, 105, 54, 255)


@dataclass(frozen=True)
class Part:
    name: str
    shape: cq.Shape
    color: Color


def _box(
    size: tuple[float, float, float],
    center: tuple[float, float, float] = (0.0, 0.0, 0.0),
    *,
    chamfer: float = 0.0,
) -> cq.Shape:
    solid = cq.Workplane("XY").box(*size)
    if chamfer:
        solid = solid.edges().chamfer(min(chamfer, min(size) * 0.2))
    return solid.translate(center).val()


def _cylinder(
    radius: float,
    length: float,
    center: tuple[float, float, float],
    *,
    axis: str = "z",
) -> cq.Shape:
    solid = cq.Workplane("XY").circle(radius).extrude(length, both=True)
    if axis == "x":
        solid = solid.rotate((0, 0, 0), (0, 1, 0), 90)
    elif axis == "y":
        solid = solid.rotate((0, 0, 0), (1, 0, 0), 90)
    return solid.translate(center).val()


def _rotate(parts: list[Part], degrees: float) -> list[Part]:
    if not degrees:
        return parts
    return [
        Part(
            part.name,
            part.shape.rotate((0, 0, 0), (0, 0, 1), degrees),
            part.color,
        )
        for part in parts
    ]


def _front_rotation(front: str) -> float:
    return {"-y": 0.0, "+x": 90.0, "+y": 180.0, "-x": -90.0}[front]


def _shaker_panel(
    *,
    name: str,
    width: float,
    height: float,
    y: float,
    z: float,
    handle_side: int,
) -> list[Part]:
    rail = min(0.065, width * 0.16, height * 0.14)
    panel_width = max(width - 2 * rail, 0.03)
    panel_height = max(height - 2 * rail, 0.03)
    parts = [
        Part(
            f"{name}-recess",
            _box((panel_width, 0.018, panel_height), (0, y, z)),
            WHITE_RECESS,
        ),
        Part(
            f"{name}-left-stile",
            _box((rail, 0.027, height), (-(width - rail) / 2, y - 0.004, z)),
            WHITE,
        ),
        Part(
            f"{name}-right-stile",
            _box((rail, 0.027, height), ((width - rail) / 2, y - 0.004, z)),
            WHITE,
        ),
        Part(
            f"{name}-top-rail",
            _box((panel_width, 0.027, rail), (0, y - 0.004, z + (height - rail) / 2)),
            WHITE,
        ),
        Part(
            f"{name}-bottom-rail",
            _box((panel_width, 0.027, rail), (0, y - 0.004, z - (height - rail) / 2)),
            WHITE,
        ),
    ]
    handle_x = handle_side * (width / 2 - rail * 0.55)
    parts.append(
        Part(
            f"{name}-handle",
            _cylinder(0.009, min(0.18, height * 0.32), (handle_x, y - 0.035, z)),
            GOLD,
        )
    )
    return parts


def cabinet(spec: dict[str, Any]) -> list[Part]:
    width, depth, height = map(float, spec["size_m"])
    front = str(spec.get("front", "-y"))
    door_count = int(spec.get("doors", 2))
    drawer_count = int(spec.get("drawers", 0))
    toe_kick = float(spec.get("toe_kick_m", 0.08 if drawer_count else 0.0))
    parts = [
        Part(
            "carcass",
            _box((width, depth, max(height - toe_kick, 0.05)), (0, 0, toe_kick / 2)),
            WHITE,
        )
    ]
    if toe_kick:
        parts.append(
            Part(
                "toe-kick",
                _box(
                    (width * 0.9, depth * 0.82, toe_kick),
                    (0, depth * 0.08, -(height - toe_kick) / 2),
                ),
                DARK_STEEL,
            )
        )
    front_y = -depth / 2 - 0.016
    usable_height = height - toe_kick - 0.025
    drawer_height = min(0.18, usable_height / max(drawer_count + 2, 3))
    door_height = usable_height - drawer_count * drawer_height
    bottom = -height / 2 + toe_kick
    for drawer_index in range(drawer_count):
        z = bottom + drawer_height * (drawer_index + 0.5)
        parts.append(
            Part(
                f"drawer-{drawer_index + 1}-front",
                _box((width - 0.025, 0.03, drawer_height - 0.012), (0, front_y, z)),
                WHITE,
            )
        )
        parts.append(
            Part(
                f"drawer-{drawer_index + 1}-handle",
                _cylinder(0.009, min(0.22, width * 0.45), (0, front_y - 0.035, z), axis="x"),
                GOLD,
            )
        )
    door_width = (width - 0.02) / door_count
    door_z = bottom + drawer_count * drawer_height + door_height / 2
    for door_index in range(door_count):
        x = -width / 2 + door_width * (door_index + 0.5)
        panels = _shaker_panel(
            name=f"door-{door_index + 1}",
            width=door_width - 0.012,
            height=door_height - 0.012,
            y=front_y,
            z=door_z,
            handle_side=1 if door_index < door_count / 2 else -1,
        )
        parts.extend(
            Part(part.name, part.shape.translate((x, 0, 0)), part.color) for part in panels
        )
    crown_height = float(spec.get("crown_m", 0.0))
    if crown_height:
        parts.append(
            Part(
                "crown",
                _box(
                    (width + 0.05, depth + 0.035, crown_height),
                    (0, -0.01, height / 2 + crown_height / 2),
                ),
                WHITE,
            )
        )
    return _rotate(parts, _front_rotation(front))


def countertop(spec: dict[str, Any]) -> list[Part]:
    size = tuple(map(float, spec["size_m"]))
    solid = cq.Workplane("XY").box(*size)
    for cutout in spec.get("cutouts", []):
        cutout_width, cutout_depth = map(float, cutout["size_m"])
        cutout_x, cutout_y = map(float, cutout["center_m"])
        cutter = (
            cq.Workplane("XY")
            .box(cutout_width, cutout_depth, size[2] + 0.1)
            .translate((cutout_x, cutout_y, 0))
        )
        solid = solid.cut(cutter)
    solid = solid.edges().chamfer(min(0.025, size[2] / 4))
    return [Part("stone", solid.val(), STONE)]


def door(spec: dict[str, Any]) -> list[Part]:
    width, depth, height = map(float, spec["size_m"])
    parts = [Part("slab", _box((width, depth, height)), WOOD)]
    panel_width = width * 0.72
    panel_height = height * 0.31
    for z in (-height * 0.24, height * 0.22):
        parts.append(
            Part(
                "raised-panel",
                _box(
                    (panel_width, depth * 0.18, panel_height), (0, -depth * 0.58, z), chamfer=0.018
                ),
                (137, 79, 42, 255),
            )
        )
    parts.append(
        Part(
            "knob",
            _cylinder(0.026, 0.025, (width * 0.38, -depth * 0.72, 0), axis="y"),
            GOLD,
        )
    )
    return parts


def hood(spec: dict[str, Any]) -> list[Part]:
    width, depth, height = map(float, spec["size_m"])
    lower = cq.Workplane("XY").rect(width, depth).workplane(offset=height * 0.45)
    upper = lower.workplane(offset=height * 0.55).rect(width * 0.48, depth * 0.55)
    canopy = upper.loft(combine=True).translate((0, 0, -height / 2)).val()
    return [
        Part("canopy", canopy, STEEL),
        Part("vent", _box((width * 0.72, depth * 0.7, 0.035), (0, -0.01, -height / 2)), DARK_STEEL),
    ]


def microwave(spec: dict[str, Any]) -> list[Part]:
    width, depth, height = map(float, spec["size_m"])
    front_y = -depth / 2 - 0.012
    return [
        Part("body", _box((width, depth, height), chamfer=0.012), DARK_STEEL),
        Part(
            "window",
            _box((width * 0.72, 0.025, height * 0.72), (-width * 0.08, front_y, 0)),
            (20, 23, 25, 255),
        ),
        Part(
            "controls", _box((width * 0.15, 0.028, height * 0.72), (width * 0.4, front_y, 0)), STEEL
        ),
    ]


def refrigerator(spec: dict[str, Any]) -> list[Part]:
    width, depth, height = map(float, spec["size_m"])
    front_y = -depth / 2 - 0.012
    upper_height = height * 0.68
    lower_height = height - upper_height - 0.025
    parts = [Part("body", _box((width, depth, height), chamfer=0.018), STEEL)]
    for side in (-1, 1):
        parts.extend(
            [
                Part(
                    f"upper-door-{side}",
                    _box(
                        (width / 2 - 0.018, 0.025, upper_height),
                        (side * width / 4, front_y, (height - upper_height) / 2),
                    ),
                    STEEL,
                ),
                Part(
                    f"upper-handle-{side}",
                    _cylinder(
                        0.012,
                        upper_height * 0.58,
                        (side * 0.055, front_y - 0.045, (height - upper_height) / 2),
                    ),
                    DARK_STEEL,
                ),
            ]
        )
    parts.append(
        Part(
            "freezer-drawer",
            _box((width - 0.02, 0.028, lower_height), (0, front_y, -height / 2 + lower_height / 2)),
            STEEL,
        )
    )
    parts.append(
        Part(
            "freezer-handle",
            _cylinder(
                0.012,
                width * 0.7,
                (0, front_y - 0.045, -height / 2 + lower_height * 0.72),
                axis="x",
            ),
            DARK_STEEL,
        )
    )
    return _rotate(parts, _front_rotation(str(spec.get("front", "-y"))))


def range_appliance(spec: dict[str, Any]) -> list[Part]:
    width, depth, height = map(float, spec["size_m"])
    front_y = -depth / 2 - 0.015
    parts = [
        Part("body", _box((width, depth, height), chamfer=0.012), STEEL),
        Part(
            "oven-window",
            _box((width * 0.76, 0.026, height * 0.48), (0, front_y, -height * 0.06)),
            DARK_STEEL,
        ),
        Part(
            "control-panel",
            _box((width * 0.92, 0.035, height * 0.13), (0, front_y - 0.005, height * 0.34)),
            DARK_STEEL,
        ),
        Part(
            "oven-handle",
            _cylinder(0.013, width * 0.74, (0, front_y - 0.055, height * 0.17), axis="x"),
            DARK_STEEL,
        ),
        Part("cooktop", _box((width, depth * 0.96, 0.025), (0, 0, height / 2 + 0.012)), DARK_STEEL),
    ]
    for x in (-width * 0.26, width * 0.26):
        for y in (-depth * 0.22, depth * 0.22):
            parts.append(
                Part("burner", _cylinder(0.075, 0.012, (x, y, height / 2 + 0.03)), DARK_STEEL)
            )
    return _rotate(parts, _front_rotation(str(spec.get("front", "-y"))))


def sink(spec: dict[str, Any]) -> list[Part]:
    width, depth, height = map(float, spec["size_m"])
    outer = cq.Workplane("XY").box(width, depth, height)
    inner = (
        cq.Workplane("XY").box(width - 0.06, depth - 0.06, height).translate((0, 0, height * 0.45))
    )
    bowl = outer.cut(inner).val()
    parts = [Part("bowl", bowl, STEEL)]
    faucet_height = float(spec.get("faucet_height_m", 0.34))
    parts.append(
        Part(
            "faucet-stem",
            _cylinder(0.018, faucet_height, (0, depth / 2 + 0.05, faucet_height / 2)),
            STEEL,
        )
    )
    parts.append(
        Part(
            "faucet-spout",
            _cylinder(
                0.014,
                0.16,
                (0, depth / 2 - 0.03, faucet_height),
                axis="y",
            ),
            STEEL,
        )
    )
    return parts


def table(spec: dict[str, Any]) -> list[Part]:
    width, depth, height = map(float, spec["size_m"])
    top = float(spec.get("top_m", 0.055))
    leg = float(spec.get("leg_m", 0.065))
    parts = [
        Part("top", _box((width, depth, top), (0, 0, height / 2 - top / 2), chamfer=0.018), WOOD)
    ]
    for x in (-width / 2 + 0.11, width / 2 - 0.11):
        for y in (-depth / 2 + 0.11, depth / 2 - 0.11):
            parts.append(Part("leg", _box((leg, leg, height - top), (x, y, -top / 2)), WOOD))
    return parts


def chair(spec: dict[str, Any]) -> list[Part]:
    width, depth, height = map(float, spec["size_m"])
    seat_height = float(spec.get("seat_height_m", 0.46))
    seat = 0.045
    leg = 0.045
    parts = [Part("seat", _box((width, depth, seat), (0, 0, seat_height - height / 2)), WOOD)]
    for x in (-width / 2 + 0.055, width / 2 - 0.055):
        for y in (-depth / 2 + 0.055, depth / 2 - 0.055):
            parts.append(
                Part(
                    "leg",
                    _box(
                        (leg, leg, seat_height - seat),
                        (x, y, -height / 2 + (seat_height - seat) / 2),
                    ),
                    WOOD,
                )
            )
    back_y = depth / 2 - 0.04
    back_height = height - seat_height
    for x in (-width / 2 + 0.055, width / 2 - 0.055):
        parts.append(
            Part(
                "back-post",
                _box(
                    (leg, leg, back_height), (x, back_y, seat_height - height / 2 + back_height / 2)
                ),
                WOOD,
            )
        )
    for x in np.linspace(-width * 0.32, width * 0.32, 5):
        parts.append(
            Part(
                "back-slat",
                _box(
                    (0.025, 0.025, back_height * 0.76),
                    (float(x), back_y, seat_height - height / 2 + back_height * 0.48),
                ),
                WOOD,
            )
        )
    parts.append(
        Part(
            "back-rail",
            _box((width, 0.05, 0.075), (0, back_y, height / 2 - 0.05)),
            WOOD,
        )
    )
    return _rotate(parts, float(spec.get("rotation_degrees", 0.0)))


def wall(spec: dict[str, Any]) -> list[Part]:
    width, depth, height = map(float, spec["size_m"])
    solid = cq.Workplane("XY").box(width, depth, height)
    for opening in spec.get("openings", []):
        opening_width, opening_height = map(float, opening["size_m"])
        opening_x, opening_z = map(float, opening["center_m"])
        cutter = (
            cq.Workplane("XY")
            .box(opening_width, depth + 0.1, opening_height)
            .translate((opening_x, 0, opening_z))
        )
        solid = solid.cut(cutter)
    return [Part("wall", solid.val(), WALL)]


BUILDERS = {
    "cabinet": cabinet,
    "chair": chair,
    "countertop": countertop,
    "door": door,
    "floor": lambda spec: [Part("floor", _box(tuple(map(float, spec["size_m"]))), FLOOR)],
    "hood": hood,
    "microwave": microwave,
    "range": range_appliance,
    "refrigerator": refrigerator,
    "sink": sink,
    "table": table,
    "wall": wall,
}


def build_entity_parts(spec: dict[str, Any]) -> list[Part]:
    kind = str(spec["geometry"])
    if kind not in BUILDERS:
        raise ValueError(f"unsupported CAD geometry: {kind}")
    parts = BUILDERS[kind](spec)
    if kind != "chair":
        parts = _rotate(parts, float(spec.get("rotation_degrees", 0.0)))
    return parts
