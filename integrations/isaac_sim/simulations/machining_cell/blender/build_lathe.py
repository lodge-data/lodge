"""CNC turning centre generator. blender -b --python build_lathe.py

Origin = floor centre, front faces -Y, 3.10 x 1.90 m, spindle axis along X at y = -0.10, z = 1.30.
Pivots the Isaac scene drives: Door_L, Door_R (slide in X), Chuck (spins about X), Carriage (slides
in X toward the chuck) with the Turret (indexes about X) inside it. Lamp_* and Screen as on the VMC.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from mc_lib import *  # noqa: E402,F403
from mc_parts import (  # noqa: E402
    cable_tray,
    chip_bin,
    conduit,
    console,
    face_seams,
    grime_bands,
    hazard_strip,
    louvres,
    oil_streaks,
    sliding_doors,
    stack_light,
    telescopic_cover,
)

XL, XR = -1.55, 1.55
YF = -0.95
YB = 0.95
AX_Y, AX_Z = -0.10, 1.30
CHUCK_FACE_X = -0.38
HEIGHT = 1.95


def base_and_shell(root):
    feet = B()
    for sx in (-1.35, 1.35):
        for sy in (-0.75, 0.75):
            feet.cyl((sx, sy, 0.0), (sx, sy, 0.08), 0.06)
    part("Feet", feet, "steel_dark", root)
    part("Base", B().boxp((-1.51, -0.91, 0.08), (1.51, 0.91, 0.80)), "cast", root)
    part("FrontLower", B().boxp((XL, YF, 0.08), (XR, YF + 0.04, 0.95)), "enclosure", root)
    part("Panel", B().boxp((-0.55, YF - 0.01, 0.20), (0.55, YF, 0.85)), "enclosure_dark", root)
    part("SideL", B().boxp((XL, YF, 0.08), (XL + 0.04, YB, HEIGHT)), "enclosure", root)
    part("SideR", B().boxp((XR - 0.04, YF, 0.08), (XR, YB, HEIGHT)), "enclosure", root)
    part("Back", B().boxp((XL, YB - 0.04, 0.08), (XR, YB, HEIGHT)), "enclosure", root)
    part("Roof", B().boxp((XL, YF, HEIGHT - 0.04), (XR, YB, HEIGHT)), "enclosure", root)
    part("Header", B().boxp((XL, YF - 0.07, 1.75), (XR, YF, HEIGHT)), "enclosure", root)
    part(
        "HeaderBand", B().boxp((XL, YF - 0.08, 1.82), (XR, YF - 0.07, 1.89)), "accent_orange", root
    )
    part("FixedL", B().boxp((XL, YF, 0.95), (-0.75, YF + 0.04, 1.75)), "enclosure", root)
    part("FixedR", B().boxp((0.75, YF, 0.95), (XR, YF + 0.04, 1.75)), "enclosure", root)
    part("DoorRail", B().boxp((XL, YF - 0.04, 0.91), (XR, YF, 0.95)), "steel_dark", root)
    louvres(root, XR, 0.1, 0.8, 0.30, count=10)


def interior(root):
    part("LinerBack", B().boxp((-1.51, 0.85, 0.80), (1.51, 0.91, 1.91)), "stainless", root)
    part("LinerTop", B().boxp((-1.51, YF + 0.04, 1.91), (1.51, 0.91, 1.95)), "stainless", root)
    part("ChipPan", B().boxp((-0.75, YF + 0.04, 0.80), (0.75, 0.85, 0.84)), "stainless", root)
    leds = B()
    leds.boxp((-0.6, -0.2, 1.90), (0.6, -0.1, 1.91))
    part("WorkLightStrip", leds, "led_white", root, bevel=0.0)
    bed = B().prism(
        (-1.20, 0, 0),
        (0, 1, 0),
        (0, 0, 1),
        [(-0.80, 0.80), (0.80, 0.80), (0.80, 1.38), (-0.80, 0.98)],
        0.0,
        2.40,
    )
    part("SlantBed", bed, "cast", root)
    rails = B()
    for y, z in ((-0.35, 1.07), (0.15, 1.20)):
        rails.boxp((-1.1, y - 0.03, z), (1.1, y + 0.03, z + 0.03))
    part("BedWays", rails, "steel", root, bevel=0.0)
    head = B().boxp((-1.50, -0.55, 0.80), (-0.62, 0.50, 1.62))
    part("Headstock", head, "enclosure", root)
    part(
        "HeadstockBand", B().boxp((-1.50, -0.56, 1.35), (-0.62, -0.55, 1.50)), "accent_orange", root
    )
    part(
        "SpindleHousing",
        B().cyl((-0.62, AX_Y, AX_Z), (-0.50, AX_Y, AX_Z), 0.22, seg=32),
        "cast",
        root,
    )
    # tailstock-side centre support
    part("Tailstock", B().boxp((1.00, AX_Y - 0.15, 1.12), (1.30, AX_Y + 0.15, 1.35)), "cast", root)


def chuck(root):
    pv = empty("Chuck", (-0.50, AX_Y, AX_Z), root)
    body = B().cyl((-0.50, AX_Y, AX_Z), (-0.42, AX_Y, AX_Z), 0.17, seg=36)
    part("ChuckBody", body, "steel", pv)
    jaws = B()
    for k in range(3):
        a = 2 * PI * k / 3 + PI / 6
        y = AX_Y + 0.10 * math.cos(a)
        z = AX_Z + 0.10 * math.sin(a)
        jaws.box(
            (CHUCK_FACE_X - 0.02, y, z),
            (0.04, 0.045, 0.06),
            rot=Matrix.Rotation(a - PI / 2, 3, "X"),
        )
    part("ChuckJaws", jaws, "steel_dark", pv)
    slot = empty("PartSlot", (CHUCK_FACE_X, AX_Y, AX_Z), pv)
    return pv, slot


def carriage(root):
    pv = empty("Carriage", (0, 0, 0), root)
    part("CarriageBlock", B().boxp((0.20, -0.55, 1.00), (0.70, 0.05, 1.28)), "enclosure", pv)
    part("CarriageBand", B().boxp((0.20, -0.56, 1.10), (0.70, -0.55, 1.18)), "accent_orange", pv)
    part("TurretMount", B().boxp((0.40, -0.30, 1.10), (0.60, 0.10, 1.30)), "cast", pv)
    tur = empty("Turret", (0.67, AX_Y, AX_Z), pv)
    part(
        "TurretDisc",
        B().cyl((0.55, AX_Y, AX_Z), (0.80, AX_Y, AX_Z), 0.20, seg=32),
        "steel_dark",
        tur,
    )
    stubs = B()
    for k in range(8):
        a = 2 * PI * k / 8
        y = AX_Y + 0.15 * math.cos(a)
        z = AX_Z + 0.15 * math.sin(a)
        stubs.cyl((0.55, y, z), (0.32, y, z), 0.022, seg=12)
        stubs.cyl((0.32, y, z), (0.26, y, z), 0.008, seg=8)
    part("TurretTools", stubs, "steel", tur, bevel=0.0)
    return pv


def exterior(root):
    # sheet-metal seams, bolts, dirt, hazard strip
    face_seams(root, "Front", "xz", XL, XR, 0.08, 0.95, YF, -1, vs=(-1.0, -0.4, 0.2, 0.8, 1.2))
    face_seams(root, "Header", "xz", XL, XR, 1.75, HEIGHT, YF - 0.07, -1, vs=(-0.75, 0.0, 0.75))
    for sx, tag in ((XL, "L"), (XR, "R")):
        out = 1 if sx > 0 else -1
        face_seams(
            root, f"Side{tag}", "yz", YF, YB, 0.08, HEIGHT, sx, out, vs=(-0.2, 0.5), hs=(1.0,)
        )
        grime_bands(root, f"Side{tag}", "yz", YF, YB, sx, out, 0.08)
        oil_streaks(
            root, f"Side{tag}", "yz", YF + 0.2, YB - 0.2, 0.2, 0.9, sx, out, seed=21 + out, count=4
        )
    grime_bands(root, "Front", "xz", XL, XR, YF, -1, 0.08)
    oil_streaks(root, "Front", "xz", XL + 0.1, XR - 0.1, 0.12, 0.85, YF, -1, seed=8, count=8)
    hazard_strip(root, "Base", -1.45, 1.45, YF, 0.10, 0.18, -1)
    # chip bin at the rear and a coolant tank against the back panel
    chip_bin(root, "ChipBin", 1.05, YB + 0.5, w=0.7, dpt=0.55, h=0.5, seed=9)
    tank = B().boxp((-1.4, YB, 0.12), (-0.6, YB + 0.55, 0.58))
    part("CoolantTank", tank, "steel_dark", root)
    part("TankLid", B().boxp((-1.38, YB + 0.02, 0.58), (-0.62, YB + 0.53, 0.61)), "brushed", root)
    part(
        "TankPump",
        B().cyl((-1.0, YB + 0.3, 0.61), (-1.0, YB + 0.3, 0.88), 0.07),
        "accent_orange",
        root,
    )
    legs = B()
    for x in (-1.35, -0.65):
        for y in (YB + 0.05, YB + 0.5):
            legs.cyl((x, y, 0.0), (x, y, 0.12), 0.03, seg=10)
    part("TankLegs", legs, "steel_dark", root, bevel=0.0)
    telescopic_cover(root, "WayCover", 0.0, 1.4, YF + 0.04, 1, 0.84, count=3, step=0.11)
    console(root, XR, YF - 0.13, 1.45, direction=1)
    stack_light(root, -1.25, -0.6, HEIGHT)
    cable_tray(root, "RoofTray", (-1.2, 0.2, HEIGHT), (1.2, 0.2, HEIGHT), width=0.22)
    conduit(
        root,
        "ConsoleCable",
        [
            (1.6, -0.98, 1.50),
            (1.6, -0.98, HEIGHT + 0.04),
            (1.6, 0.2, HEIGHT + 0.04),
            (1.2, 0.2, HEIGHT + 0.04),
        ],
    )


def build():
    reset()
    root = empty("lathe", (0, 0, 0))
    base_and_shell(root)
    sliding_doors(root, -0.75, 0.75, 0.95, 1.75, YF)
    interior(root)
    _, slot = chuck(root)
    carriage(root)
    exterior(root)
    empty("WorkLight", (0, AX_Y, 1.85), root)
    save_all(
        "lathe",
        sidecar=dict(
            part_slot=[CHUCK_FACE_X, AX_Y, AX_Z],
            part_axis="x",
            door_travel=0.70,
            carriage_travel=0.45,
            chuck_pivot=[-0.50, AX_Y, AX_Z],
            turret_pivot=[0.67, AX_Y, AX_Z],
            front_y=YF - 0.12,
            work_light=[0, AX_Y, 1.85],
        ),
    )
    return slot


if __name__ == "__main__":
    build()
