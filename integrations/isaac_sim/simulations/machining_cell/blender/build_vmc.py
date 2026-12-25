"""Vertical machining centre generator. blender -b --python build_vmc.py [-- 5ax|3ax|both]

Origin = floor centre, front faces -Y, enclosure 2.30 x 2.10 m. Moving parts are children of pivots
the Isaac scene drives: Door_L, Door_R (slide in X), Head (slides in Z), Table (rotates about Z on
the 5-axis machine, slides in X on the 3-axis one). Lamp_* are the stack-light lenses and Screen is
the control display; the scene rebinds their materials to show machine state. No logos.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import dims  # noqa: E402
from mc_lib import *  # noqa: E402,F403
from mc_parts import (  # noqa: E402
    bellows,
    cable_tray,
    chip_bin,
    chip_conveyor,
    conduit,
    console,
    face_seams,
    grime_bands,
    hazard_strip,
    louvres,
    oil_streaks,
    sliding_doors,
    stack_light,
)

X0, X1 = -1.15, 1.15
YF = -1.05  # front face of the fixed panels
TY = dims.VMC_TABLE_Y


def shell(root, accent):
    plinth_feet = B()
    for sx in (-0.95, 0.95):
        for sy in (-0.9, 0.9):
            plinth_feet.cyl((sx, sy, 0.0), (sx, sy, 0.07), 0.06)
    part("Feet", plinth_feet, "steel_dark", root)
    part("Plinth", B().boxp((-1.12, -1.02, 0.07), (1.12, 1.02, 0.42)), "cast", root)
    part("FrontLower", B().boxp((X0, YF, 0.42), (X1, YF + 0.04, 0.92)), "enclosure", root)
    part("ServiceDoor", B().boxp((-0.6, YF - 0.01, 0.50), (0.6, YF, 0.85)), "enclosure_dark", root)
    part("SideL", B().boxp((X0, YF, 0.42), (X0 + 0.04, 1.05, 2.15)), "enclosure", root)
    part("SideR", B().boxp((X1 - 0.04, YF, 0.42), (X1, 1.05, 2.15)), "enclosure", root)
    part("Back", B().boxp((X0, 1.01, 0.42), (X1, 1.05, 2.15)), "enclosure", root)
    part("Roof", B().boxp((X0, YF, 2.15), (X1, 1.05, 2.19)), "enclosure", root)
    part("Header", B().boxp((X0, YF - 0.07, 1.98), (X1, YF, 2.19)), "enclosure", root)
    part("HeaderBand", B().boxp((X0, YF - 0.08, 2.05), (X1, YF - 0.07, 2.12)), accent, root)
    part("FixedL", B().boxp((X0, YF, 0.92), (-0.57, YF + 0.04, 1.98)), "enclosure", root)
    part("FixedR", B().boxp((0.57, YF, 0.92), (X1, YF + 0.04, 1.98)), "enclosure", root)
    part("DoorRail", B().boxp((X0, YF - 0.04, 0.88), (X1, YF, 0.92)), "steel_dark", root)
    louvres(root, X1, 0.2, 0.8, 1.00)
    # sheet-metal seams, bolt rows, dirt and coolant film
    face_seams(root, "Front", "xz", X0, X1, 0.42, 0.92, YF, -1, vs=(-0.6, 0.0, 0.6))
    face_seams(root, "Header", "xz", X0, X1, 1.98, 2.19, YF - 0.07, -1, vs=(-0.6, 0.6))
    for sx, tag in ((X0, "L"), (X1, "R")):
        out = 1 if sx > 0 else -1
        face_seams(
            root, f"Side{tag}", "yz", YF, 1.05, 0.42, 2.15, sx, out, vs=(-0.2, 0.7), hs=(1.3,)
        )
        grime_bands(root, f"Side{tag}", "yz", YF, 1.05, sx, out, 0.42)
        oil_streaks(
            root, f"Side{tag}", "yz", YF + 0.2, 0.9, 0.5, 1.2, sx, out, seed=11 + out, count=4
        )
    grime_bands(root, "Front", "xz", X0, X1, YF, -1, 0.42)
    oil_streaks(root, "Front", "xz", X0 + 0.1, X1 - 0.1, 0.45, 0.9, YF, -1, seed=5, count=7)
    hazard_strip(root, "Plinth", -1.1, 1.1, -1.02, 0.10, 0.20, -1)


def interior(root, five_axis):
    part("LinerBack", B().boxp((-1.11, 0.97, 0.50), (1.11, 1.01, 2.11)), "stainless", root)
    part("LinerL", B().boxp((-1.11, YF + 0.04, 0.50), (-1.07, 0.97, 2.11)), "stainless", root)
    part("LinerR", B().boxp((1.07, YF + 0.04, 0.50), (1.11, 0.97, 2.11)), "stainless", root)
    part("LinerTop", B().boxp((-1.11, YF + 0.04, 2.11), (1.11, 0.97, 2.15)), "stainless", root)
    part("ChipTray", B().boxp((-1.07, YF + 0.04, 0.42), (1.07, 0.97, 0.55)), "stainless", root)
    leds = B()
    for x in (-0.6, 0.6):
        leds.boxp((x - 0.04, -0.5, 2.095), (x + 0.04, 0.4, 2.11))
    part("WorkLightStrips", leds, "led_white", root, bevel=0.0)
    part("Column", B().boxp((-0.55, 0.45, 0.42), (0.55, 0.97, 2.40)), "cast", root)
    bellows(root, "ZCover", 0.0, 0.35, 0.60, 1.30, 0.50, 0.20)
    part("ColumnCap", B().boxp((-0.58, 0.42, 2.19), (0.58, 1.0, 2.55)), "enclosure", root)
    rails = B()
    for x in (-0.28, 0.28):
        rails.boxp((x - 0.03, 0.42, 0.55), (x + 0.03, 0.45, 2.10))
    part("HeadRails", rails, "steel", root, bevel=0.0)
    magazine = B().cyl((-0.78, 0.45, 1.82), (-0.78, 0.45, 2.11), 0.03)
    magazine.cyl((-0.78, 0.45, 1.75), (-0.78, 0.45, 1.82), 0.26, seg=32)
    for k in range(12):
        a = 2 * PI * k / 12
        pos = (-0.78 + 0.235 * math.cos(a), 0.45 + 0.235 * math.sin(a))
        magazine.cyl((pos[0], pos[1], 1.55), (pos[0], pos[1], 1.75), 0.022, seg=10)
    part("ToolMagazine", magazine, "steel_dark", root)
    # work holding on the table is part of the Table pivot
    if five_axis:
        part("Saddle", B().boxp((-0.45, TY - 0.45, 0.55), (0.45, TY + 0.45, 0.62)), "cast", root)
        sup = B()
        for x0, x1 in ((-0.52, -0.40), (0.40, 0.52)):
            sup.boxp((x0, TY - 0.15, 0.62), (x1, TY + 0.15, 1.00))
        part("TrunnionSupports", sup, "cast", root)
        part(
            "Cradle",
            B().boxp((-0.40, TY - 0.25, 0.76), (0.40, TY + 0.25, 0.84)),
            "steel_dark",
            root,
        )
        return empty("Table", (0, TY, 0.84), root)
    part("Saddle", B().boxp((-0.45, TY - 0.45, 0.55), (0.45, TY + 0.45, 0.62)), "cast", root)
    return empty("Table", (0, TY, 0.84), root)


def table_top(table, five_axis):
    if not five_axis:  # the 3-axis table rides on a riser that slides with it
        part(
            "TableBase", B().boxp((-0.50, TY - 0.40, 0.62), (0.50, TY + 0.40, 0.84)), "cast", table
        )
    disc = B().cyl((0, TY, 0.84), (0, TY, 0.88), 0.30 if five_axis else 0.34, seg=40)
    part("TableDisc", disc, "stainless", table)
    slots = B()
    for k in range(-2, 3):
        slots.boxp((-0.28, TY + k * 0.1 - 0.008, 0.88), (0.28, TY + k * 0.1 + 0.008, 0.882))
    part("TSlots", slots, "steel_dark", table, bevel=0.0)
    part(
        "FixtureBlock",
        B().boxp((-0.13, TY - 0.11, 0.88), (0.13, TY + 0.11, 0.92)),
        "steel_dark",
        table,
    )
    jaws = B()
    jaws.boxp((-0.13, TY - 0.11, 0.92), (-0.10, TY + 0.11, 0.99))
    jaws.boxp((0.10, TY - 0.11, 0.92), (0.13, TY + 0.11, 0.99))
    part("ViseJaws", jaws, "steel", table)
    return empty("PartSlot", (0, TY, dims.VMC_TABLE_Z), table)


def head(root):
    pv = empty("Head", (0, 0, 0), root)
    part("HeadHousing", B().boxp((-0.30, TY - 0.20, 1.62), (0.30, 0.45, 2.10)), "enclosure", pv)
    part("HeadBand", B().boxp((-0.30, TY - 0.21, 1.70), (0.30, TY - 0.20, 1.78)), "accent_grey", pv)
    spindle = B().cyl((0, TY, 1.50), (0, TY, 1.62), 0.075, seg=28)
    part("SpindleNose", spindle, "steel_dark", pv)
    holder = B().cyl((0, TY, 1.40), (0, TY, 1.50), 0.05, r2=0.03, seg=24)
    part("ToolHolder", holder, "steel", pv)
    part("Endmill", B().cyl((0, TY, 1.28), (0, TY, 1.40), 0.012, seg=12), "chrome", pv, bevel=0.0)
    nozzles = B()
    for x in (-0.12, 0.12):
        nozzles.cyl((x, TY - 0.20, 1.45), (x, TY - 0.20, 1.62), 0.008, seg=10)
    part("Nozzles", nozzles, "chrome", pv, bevel=0.0)
    return pv


def exterior(root):
    tank = B().boxp((X1, -0.20, 0.10), (X1 + 0.50, 0.80, 0.55))
    part("CoolantTank", tank, "steel_dark", root)
    legs = B()
    for x in (X1 + 0.05, X1 + 0.45):
        for y in (-0.15, 0.75):
            legs.cyl((x, y, 0.0), (x, y, 0.10), 0.03, seg=10)
    part("TankLegs", legs, "steel_dark", root, bevel=0.0)
    part("TankLid", B().boxp((X1 + 0.02, -0.18, 0.55), (X1 + 0.48, 0.78, 0.58)), "steel", root)
    part("Pump", B().cyl((X1 + 0.25, 0.3, 0.58), (X1 + 0.25, 0.3, 0.82), 0.07), "accent_grey", root)
    console(root, X1, YF - 0.13, 1.55, direction=1)
    cable_tray(root, "RoofTray", (-1.0, -0.55, 2.19), (1.10, -0.55, 2.19), width=0.22)
    conduit(
        root,
        "ConsoleCable",
        [(1.28, -1.0, 1.66), (1.28, -1.0, 2.23), (1.28, -0.55, 2.23), (1.10, -0.55, 2.23)],
    )
    mist = B().boxp((-1.08, 0.25, 2.19), (-0.64, 0.9, 2.60))
    part("MistCollector", mist, "enclosure_b", root)
    part(
        "MistDuct", B().cyl((-0.86, 0.57, 2.60), (-0.86, 0.57, 2.95), 0.08, seg=16), "brushed", root
    )
    stack_light(root, 0.95, -0.85, 2.19)


def five_axis_extras(root):
    """5-axis machine only: chip conveyor out the left side with a bin under its discharge."""
    chip_conveyor(root, "Conveyor", -1.12, 0.25, 0.5, d=-1)
    chip_bin(root, "ConvBin", -1.95, 0.25, seed=5)


def build(name, accent, five_axis):
    reset()
    root = empty(name, (0, 0, 0))
    shell(root, accent)
    if five_axis:
        five_axis_extras(root)
    sliding_doors(root, -0.575, 0.575, 0.92, 1.98, YF)
    table = interior(root, five_axis)
    slot = table_top(table, five_axis)
    head(root)
    exterior(root)
    empty("WorkLight", (0, TY, 2.05), root)
    save_all(
        name,
        sidecar=dict(
            part_slot=[0, TY, dims.VMC_TABLE_Z],
            door_travel=dims.VMC_DOOR_TRAVEL,
            head_travel=0.30,
            table_motion="rotate_c" if five_axis else "slide_x",
            table_pivot=[0, TY, 0.84],
            front_y=YF - 0.12,
            work_light=[0, TY, 2.05],
            stack_light_top=2.77,
        ),
    )
    return slot


if __name__ == "__main__":
    which = sys.argv[sys.argv.index("--") + 1] if "--" in sys.argv else "both"
    if which in ("5ax", "both"):
        build("vmc_5ax", "accent_teal", True)
    if which in ("3ax", "both"):
        build("vmc_3ax", "accent_blue", False)
