"""Bridge coordinate measuring machine with its control desk. blender -b --python build_cmm.py

Origin = floor centre of the granite table, front faces -Y. Pivots the Isaac scene drives:
Bridge (slides in Y), Carriage (slides in X along the beam), Quill (slides in Z). The desk with the
monitor stands at +X; the monitor face is `Screen`. Lamp_* are the signal tower lenses.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import dims  # noqa: E402
from mc_lib import *  # noqa: E402,F403
from mc_parts import face_seams, grime_bands, oil_streaks, stack_light  # noqa: E402

TABLE_Z = dims.CMM_TABLE_Z
QUILL_TIP_REST = 1.10


def frame_and_table(root):
    legs = B()
    for sx in (-0.50, 0.50):
        for sy in (-0.65, 0.65):
            legs.boxp((sx - 0.04, sy - 0.04, 0.0), (sx + 0.04, sy + 0.04, 0.70))
    part("FrameLegs", legs, "cast", root)
    rails = B()
    for sx in (-0.50, 0.50):
        rails.boxp((sx - 0.05, -0.70, 0.70), (sx + 0.05, 0.70, 0.75))
    for sy in (-0.65, 0.65):
        rails.boxp((-0.55, sy - 0.05, 0.70), (0.55, sy + 0.05, 0.75))
    part("FrameRails", rails, "cast", root)
    brace = B()
    for sy in (-0.65, 0.65):
        brace.boxp((-0.46, sy - 0.02, 0.25), (0.46, sy + 0.02, 0.29))
    for sx in (-0.50, 0.50):
        brace.boxp((sx - 0.02, -0.61, 0.25), (sx + 0.02, 0.61, 0.29))
    part("FrameBrace", brace, "cast", root)
    part(
        "GraniteTable", B().boxp((-0.45, -0.70, 0.75), (0.45, 0.70, TABLE_Z)), "granite_black", root
    )
    way = B()
    for sx in (-1, 1):
        way.boxp((sx * 0.45, -0.70, 0.85), (sx * 0.60, 0.70, TABLE_Z))
    part("GraniteWays", way, "granite_grey", root)
    part(
        "FixturePlate",
        B().boxp((-0.25, -0.30, TABLE_Z), (0.25, 0.30, TABLE_Z + 0.03)),
        "steel_dark",
        root,
    )
    clamps = B()
    for sx in (-0.22, 0.22):
        for sy in (-0.27, 0.27):
            clamps.boxp(
                (sx - 0.025, sy - 0.025, TABLE_Z + 0.03), (sx + 0.025, sy + 0.025, TABLE_Z + 0.05)
            )
    part("FixtureClamps", clamps, "steel", root)
    return empty("PartSlot", (0, 0, TABLE_Z + 0.03), root)


def bridge(root):
    pv = empty("Bridge", (0, 0, 0), root)
    legs = B()
    for sx in (-1, 1):
        legs.boxp(
            (sx * 0.46 if sx > 0 else -0.60, -0.09, TABLE_Z),
            (0.60 if sx > 0 else sx * 0.46, 0.09, 1.62),
        )
    part("BridgeLegs", legs, "granite_grey", pv)
    part("BridgeBeam", B().boxp((-0.62, -0.10, 1.55), (0.62, 0.10, 1.75)), "granite_grey", pv)
    car = empty("Carriage", (0, 0, 0), pv)
    part("CarriageBlock", B().boxp((-0.10, -0.16, 1.50), (0.10, 0.10, 1.80)), "enclosure", car)
    part("CarriageBand", B().boxp((-0.10, -0.17, 1.58), (0.10, -0.16, 1.64)), "accent_blue", car)
    quill = empty("Quill", (0, 0, 0), car)
    tip = QUILL_TIP_REST
    part("QuillTube", B().boxp((-0.03, -0.14, tip + 0.14), (0.03, -0.08, 1.70)), "steel", quill)
    part(
        "ProbeHead",
        B().boxp((-0.045, -0.15, tip + 0.08), (0.045, -0.07, tip + 0.14)),
        "black",
        quill,
    )
    part(
        "Stylus",
        B().cyl((0, -0.11, tip + 0.012), (0, -0.11, tip + 0.08), 0.004, seg=8),
        "chrome",
        quill,
        bevel=0.0,
    )
    part("Ruby", B().sphere((0, -0.11, tip + 0.006), 0.007, seg=12), "red", quill, bevel=0.0)
    return pv


def desk(root):
    top_z0, top_z1 = 0.72, 0.76
    part("DeskTop", B().boxp((0.95, -0.35, top_z0), (1.75, 0.35, top_z1)), "panel_grey", root)
    legs = B()
    for x in (0.97, 1.73):
        for y in (-0.33, 0.33):
            legs.boxp((x - 0.025, y - 0.025, 0.0), (x + 0.025, y + 0.025, top_z0))
    part("DeskLegs", legs, "steel_dark", root)
    part("Tower", B().boxp((1.45, 0.05, 0.05), (1.70, 0.30, 0.45)), "enclosure_dark", root)
    part("Tower_Feet", B().boxp((1.45, 0.05, 0.0), (1.70, 0.30, 0.05)), "rubber", root)
    part(
        "Keyboard",
        B().boxp((1.00, -0.18, top_z1), (1.18, 0.14, top_z1 + 0.02)),
        "enclosure_dark",
        root,
    )
    part(
        "MonitorFoot", B().boxp((1.45, -0.12, top_z1), (1.60, 0.12, top_z1 + 0.015)), "black", root
    )
    part("MonitorNeck", B().boxp((1.51, -0.03, top_z1), (1.55, 0.03, top_z1 + 0.20)), "black", root)
    part(
        "MonitorBody",
        B().boxp((1.49, -0.30, top_z1 + 0.15), (1.52, 0.30, top_z1 + 0.52)),
        "black",
        root,
    )
    part(
        "Screen",
        B().boxp((1.485, -0.28, top_z1 + 0.17), (1.49, 0.28, top_z1 + 0.50)),
        "screen",
        root,
        bevel=0.0,
    )
    stack_light(root, 1.68, -0.28, top_z1)


def skirts(root):
    """Sheet-metal skirts closing in the frame, with seams and dirt at the foot."""
    for name, a, b in (("F", (-0.55, -0.70), (0.55, -0.685)), ("B", (-0.55, 0.685), (0.55, 0.70))):
        part(f"Skirt{name}", B().boxp((a[0], a[1], 0.08), (b[0], b[1], 0.70)), "enclosure_b", root)
    for name, x in (("L", -0.56), ("R", 0.56)):
        part(
            f"Skirt{name}",
            B().boxp((x - 0.007, -0.70, 0.08), (x + 0.007, 0.70, 0.70)),
            "enclosure_b",
            root,
        )
    face_seams(root, "SkirtFront", "xz", -0.55, 0.55, 0.08, 0.70, -0.70, -1, vs=(-0.18, 0.18))
    grime_bands(root, "SkirtFront", "xz", -0.55, 0.55, -0.70, -1, 0.08)
    oil_streaks(root, "SkirtFront", "xz", -0.5, 0.5, 0.1, 0.6, -0.70, -1, seed=41, count=4)
    probe = B().boxp((0.30, 0.46, TABLE_Z), (0.42, 0.63, TABLE_Z + 0.04))
    for k in range(4):
        probe.cyl(
            (0.325 + k * 0.025, 0.545, TABLE_Z + 0.04),
            (0.325 + k * 0.025, 0.545, TABLE_Z + 0.09),
            0.005,
            seg=8,
        )
    part("ProbeRack", probe, "black", root)


def build():
    reset()
    root = empty("cmm", (0, 0, 0))
    slot = frame_and_table(root)
    bridge(root)
    desk(root)
    skirts(root)
    empty("WorkLight", (0, 0, 2.2), root)
    save_all(
        "cmm",
        sidecar=dict(
            part_slot=[0, 0, TABLE_Z + 0.03],
            bridge_travel_y=0.45,
            carriage_travel_x=0.35,
            quill_tip_rest_z=QUILL_TIP_REST,
            work_light=[0, 0, 2.2],
            screen_normal=[-1, 0, 0],
        ),
    )
    return slot


if __name__ == "__main__":
    build()
