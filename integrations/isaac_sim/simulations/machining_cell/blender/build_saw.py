"""Horizontal band saw with a roller feed table. blender -b --python build_saw.py

Origin = floor centre of the saw base, front faces -Y. Stock lies along Y in the vise (the cut plane
is XZ at y = -0.05). SawHead hinges about the X axis through (0, 0.38, 0.95): rotating it by
+HEAD_DROP_DEG about X lowers the blade through the stock. Lamp_* are the signal tower lenses.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from mc_lib import *  # noqa: E402,F403
from mc_parts import (  # noqa: E402
    conduit,
    face_seams,
    grime_bands,
    hazard_strip,
    oil_streaks,
    stack_light,
)

HINGE = (0.0, 0.38, 0.95)
BLADE_Y = -0.05
HEAD_DROP_DEG = 18.0
TABLE_TOP = 0.88


def base(root):
    feet = B()
    for sx in (-0.7, 0.7):
        for sy in (-0.32, 0.32):
            feet.cyl((sx, sy, 0.0), (sx, sy, 0.06), 0.05)
    part("Feet", feet, "steel_dark", root)
    part("Cabinet", B().boxp((-0.80, -0.40, 0.06), (0.80, 0.40, 0.80)), "accent_grey", root)
    doors = B()
    for x0, x1 in ((-0.74, -0.04), (0.04, 0.74)):
        doors.boxp((x0, -0.405, 0.14), (x1, -0.40, 0.74))
    part("CabinetDoors", doors, "enclosure", root, bevel=0.0)
    part("Tray", B().boxp((-0.80, -0.42, 0.80), (0.80, 0.42, 0.84)), "stainless", root)
    part("TablePlate", B().boxp((-0.25, -0.38, 0.84), (0.25, 0.22, TABLE_TOP)), "steel", root)
    jaws = B()
    for x0, x1 in ((-0.14, -0.09), (0.09, 0.14)):
        jaws.boxp((x0, -0.32, TABLE_TOP), (x1, BLADE_Y - 0.05, 0.99))
        jaws.boxp((x0, BLADE_Y + 0.05, TABLE_TOP), (x1, 0.20, 0.99))
    part("ViseJaws", jaws, "steel_dark", root)
    part("HingeBracket", B().boxp((-0.66, 0.30, 0.84), (0.66, 0.42, 0.95)), "cast", root)
    part(
        "HingePin",
        B().cyl((-0.70, HINGE[1], HINGE[2]), (0.70, HINGE[1], HINGE[2]), 0.03, seg=18),
        "steel",
        root,
    )
    # control box and stack light
    part("ControlBox", B().boxp((0.40, -0.46, 0.55), (0.74, -0.40, 0.78)), "enclosure_dark", root)
    part("Screen", B().boxp((0.44, -0.465, 0.66), (0.70, -0.46, 0.76)), "screen", root, bevel=0.0)
    btn = B()
    for k, x in enumerate((0.46, 0.54, 0.62, 0.70)):
        btn.cyl((x, -0.46, 0.60), (x, -0.475, 0.60), 0.015, seg=12)
    part("Buttons", btn, "yellow", root, bevel=0.0)
    stack_light(root, 0.74, 0.0, 0.84)
    face_seams(root, "Cab", "xz", -0.80, 0.80, 0.06, 0.80, -0.40, -1, vs=(-0.4, 0.0, 0.4))
    face_seams(root, "CabSide", "yz", -0.40, 0.40, 0.06, 0.80, 0.80, 1, vs=(0.0,))
    grime_bands(root, "Cab", "xz", -0.80, 0.80, -0.40, -1, 0.06)
    oil_streaks(root, "Cab", "xz", -0.7, 0.3, 0.1, 0.7, -0.40, -1, seed=31, count=5)
    hazard_strip(root, "Saw", -0.78, 0.78, -0.40, 0.065, 0.12, -1)
    conduit(root, "ControlCable", [(0.72, -0.43, 0.64), (0.77, -0.41, 0.64), (0.77, -0.41, 0.014)])
    bar = B().cyl((-1.86, 0.0, 0.74), (-0.1, 0.0, 0.74), 0.035, seg=20)
    part("StockBar", bar, "blank_manifold", root, bevel=0.0)


def feed_table(root):
    legs = B()
    for x in (-1.85, -0.95):
        for y in (-0.18, 0.18):
            legs.boxp((x - 0.03, y - 0.03, 0.0), (x + 0.03, y + 0.03, 0.62))
    part("FeedLegs", legs, "steel_dark", root)
    frame = B()
    for y in (-0.18, 0.18):
        frame.boxp((-1.90, y - 0.03, 0.62), (-0.80, y + 0.03, 0.68))
    frame.boxp((-1.90, -0.18, 0.62), (-1.84, 0.18, 0.68))
    part("FeedFrame", frame, "accent_grey", root)
    rollers = B()
    for k in range(8):
        x = -1.82 + k * 0.13
        rollers.cyl((x, -0.17, 0.70), (x, 0.17, 0.70), 0.03, seg=16)
    part("Rollers", rollers, "galv", root, bevel=0.0)
    part("FeedStop", B().boxp((-1.02, 0.15, 0.68), (-0.98, 0.20, 0.82)), "yellow", root)
    # bridge between feed table and saw table so the bar can slide through
    part("TableLink", B().boxp((-0.95, -0.12, 0.62), (-0.80, 0.12, 0.84)), "accent_grey", root)


def head(root):
    pv = empty("SawHead", HINGE, root)
    links = B()
    for x0, x1 in ((-0.62, -0.30), (0.30, 0.62)):
        links.boxp((x0, 0.30, 0.95), (x1, 0.40, 1.05))
    part("HeadLinks", links, "cast", pv)
    housings = B()
    for x0, x1 in ((-0.64, -0.30), (0.30, 0.64)):
        housings.boxp((x0, -0.22, 1.05), (x1, 0.42, 1.45))
    part("WheelHousings", housings, "enclosure", pv)
    bands = B()
    for x0, x1 in ((-0.64, -0.30), (0.30, 0.64)):
        bands.boxp((x0, -0.23, 1.20), (x1, -0.22, 1.30))
    part("HousingBands", bands, "accent_orange", pv, bevel=0.0)
    part("TopBridge", B().boxp((-0.64, 0.30, 1.38), (0.64, 0.42, 1.50)), "enclosure", pv)
    arms = B()
    arms.boxp((-0.32, -0.12, 1.03), (-0.14, 0.00, 1.09))
    arms.boxp((0.14, -0.12, 1.03), (0.32, 0.00, 1.09))
    # the guide arms hang from the housings
    arms.boxp((-0.32, -0.12, 1.05), (-0.30, 0.00, 1.09))
    arms.boxp((0.30, -0.12, 1.05), (0.32, 0.00, 1.09))
    part("GuideArms", arms, "steel_dark", pv)
    part(
        "Blade",
        B().boxp((-0.30, BLADE_Y - 0.002, 1.03), (0.30, BLADE_Y + 0.002, 1.07)),
        "chrome",
        pv,
        bevel=0.0,
    )
    guard = B().boxp((-0.14, -0.16, 1.09), (0.14, 0.02, 1.12))
    part("BladeGuard", guard, "accent_grey", pv)
    return pv


def build():
    reset()
    root = empty("saw", (0, 0, 0))
    base(root)
    feed_table(root)
    head(root)
    empty("PartSlot", (0, BLADE_Y, TABLE_TOP), root)
    save_all(
        "saw",
        sidecar=dict(
            part_slot=[0, BLADE_Y, TABLE_TOP],
            part_axis="y",
            hinge=list(HINGE),
            head_drop_deg=HEAD_DROP_DEG,
            work_light=[0, BLADE_Y, 1.5],
            front_y=-0.46,
        ),
    )


if __name__ == "__main__":
    build()
