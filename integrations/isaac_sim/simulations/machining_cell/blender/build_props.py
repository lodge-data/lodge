"""Racks, cart, tray tables, benches, robot pedestal, shipping crate and scrap bin.

blender -b --python build_props.py [-- name ...]     (no names builds all)
Every prop's origin is its floor centre. Totes are where parts sit: the slot positions the scene
uses come from dims.py, the same numbers used here.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import dims  # noqa: E402
from mc_lib import *  # noqa: E402,F403


def tote(root, name, cx, cy, z, key="tote_blue", size=dims.TOTE_SIZE):
    """Open tray whose bottom face is at z."""
    sx, sy, sz = size
    t = 0.012
    b = B()
    b.boxp((cx - sx / 2, cy - sy / 2, z), (cx + sx / 2, cy + sy / 2, z + 0.02))
    b.boxp((cx - sx / 2, cy - sy / 2, z), (cx + sx / 2, cy - sy / 2 + t, z + sz))
    b.boxp((cx - sx / 2, cy + sy / 2 - t, z), (cx + sx / 2, cy + sy / 2, z + sz))
    b.boxp((cx - sx / 2, cy - sy / 2, z), (cx - sx / 2 + t, cy + sy / 2, z + sz))
    b.boxp((cx + sx / 2 - t, cy - sy / 2, z), (cx + sx / 2, cy + sy / 2, z + sz))
    part(name, b, key, root, bevel=0.003)


def rack(name, size, levels, per_level, tote_keys=("tote_blue",)):
    reset()
    root = empty(name, (0, 0, 0))
    sx, sy, sz = size
    hx, hy = sx / 2 - 0.03, sy / 2 - 0.03
    up = B()
    for x in (-hx, hx):
        for y in (-hy, hy):
            up.boxp((x - 0.03, y - 0.03, 0.0), (x + 0.03, y + 0.03, sz))
    part("Uprights", up, "rack_blue", root)
    beams, decks = B(), B()
    for z in list(levels) + [sz]:
        top = z - 0.04 if z != sz else z
        beams.boxp((-hx, -hy - 0.025, top - 0.10), (hx, -hy + 0.025, top))
        beams.boxp((-hx, hy - 0.025, top - 0.10), (hx, hy + 0.025, top))
        for x in (-hx, hx):
            beams.boxp((x - 0.025, -hy, top - 0.10), (x + 0.025, hy, top))
    for z in levels:
        decks.boxp((-hx + 0.025, -hy + 0.025, z - 0.04), (hx - 0.025, hy - 0.025, z))
    part("Beams", beams, "rack_orange", root)
    part("Decks", decks, "galv", root)
    centres = dims.rack_tote_centres(size, levels, per_level)
    for k, (x, y, z) in enumerate(centres):
        tote(root, f"Tote_{k:02d}", x, y, z - 0.02, tote_keys[k % len(tote_keys)])
    save_all(name, sidecar=dict(tote_centres=centres, part_offsets=dims.tote_part_offsets()))


def cart():
    reset()
    root = empty("cart", (0, 0, 0))
    sx, sy, _ = dims.CART_SIZE
    hx, hy = sx / 2 - 0.03, sy / 2 - 0.03
    posts = B()
    for x in (-hx, hx):
        for y in (-hy, hy):
            posts.boxp((x - 0.02, y - 0.02, 0.10), (x + 0.02, y + 0.02, 0.95))
    part("Posts", posts, "steel", root)
    shelves = B()
    for z in dims.CART_SHELVES:
        shelves.boxp((-sx / 2 + 0.02, -sy / 2 + 0.02, z - 0.03), (sx / 2 - 0.02, sy / 2 - 0.02, z))
    part("Shelves", shelves, "galv", root)
    part(
        "Handle",
        B().boxp((-hx - 0.04, -hy - 0.02, 0.91), (-hx + 0.04, hy + 0.02, 0.96)),
        "steel_dark",
        root,
    )
    brackets, wheels = B(), B()
    for x in (-hx, hx):
        for y in (-hy, hy):
            brackets.boxp((x - 0.03, y - 0.03, 0.09), (x + 0.03, y + 0.03, 0.10))
            wheels.cyl((x, y - 0.018, 0.05), (x, y + 0.018, 0.05), 0.05, seg=16)
    part("CasterBrackets", brackets, "steel_dark", root, bevel=0.0)
    part("Wheels", wheels, "rubber", root, bevel=0.0)
    centres = [(0.0, 0.0, z + 0.02) for z in dims.CART_SHELVES]
    for k, (x, y, z) in enumerate(centres):
        tote(root, f"Tote_{k:02d}", x, y, z - 0.02, "tote_grey" if k else "tote_blue")
    save_all("cart", sidecar=dict(tote_centres=centres, part_offsets=dims.tote_part_offsets()))


def tray_table(name="tray_table"):
    reset()
    root = empty(name, (0, 0, 0))
    legs = B()
    for x in (-0.33, 0.33):
        for y in (-0.21, 0.21):
            legs.boxp((x - 0.02, y - 0.02, 0.0), (x + 0.02, y + 0.02, 0.72))
    part("Legs", legs, "steel_dark", root)
    part("Top", B().boxp((-0.375, -0.25, 0.72), (0.375, 0.25, 0.75)), "accent_grey", root)
    part("Brace", B().boxp((-0.33, -0.19, 0.25), (0.33, -0.17, 0.28)), "steel_dark", root)
    tote(root, "Tote_00", 0.0, 0.0, 0.75)
    save_all(
        name, sidecar=dict(tote_centres=[(0.0, 0.0, 0.77)], part_offsets=dims.tote_part_offsets())
    )


def bench(name, packing):
    reset()
    root = empty(name, (0, 0, 0))
    legs = B()
    for x in (-0.85, 0.85):
        for y in (-0.35, 0.35):
            legs.boxp((x - 0.04, y - 0.04, 0.0), (x + 0.04, y + 0.04, 0.86))
    part("Legs", legs, "steel_dark", root)
    part("Top", B().boxp((-0.90, -0.40, 0.86), (0.90, 0.40, 0.90)), "wood", root)
    part("LowerShelf", B().boxp((-0.85, -0.35, 0.25), (0.85, 0.35, 0.28)), "galv", root)
    part("BackPanel", B().boxp((-0.90, 0.38, 0.90), (0.90, 0.40, 1.60)), "panel_grey", root)
    rail = B().boxp((-0.85, 0.34, 1.20), (0.85, 0.38, 1.24))
    part("ToolRail", rail, "steel_dark", root)
    tote(root, "Tote_00", -0.45, 0.0, 0.90, "tote_grey" if packing else "tote_blue")
    if packing:
        boxes = B()
        for k, x in enumerate((0.25, 0.55, 0.80)):
            boxes.boxp((x - 0.12, 0.05, 0.90), (x + 0.12, 0.32, 0.90 + 0.12 + 0.03 * k))
        part("Cartons", boxes, "cardboard", root)
        part("Scale", B().boxp((0.30, -0.30, 0.90), (0.60, -0.08, 0.95)), "steel", root)
        part(
            "ScaleDisplay",
            B().boxp((0.40, -0.095, 0.95), (0.50, -0.08, 0.99)),
            "screen",
            root,
            bevel=0.0,
        )
        slot = (0.45, -0.19, 0.95)
    else:
        part("VisePost", B().boxp((0.55, -0.35, 0.90), (0.80, -0.15, 0.96)), "cast", root)
        part("ViseBody", B().boxp((0.55, -0.35, 0.96), (0.80, -0.15, 1.02)), "accent_orange", root)
        part("ViseJaw", B().boxp((0.58, -0.40, 1.00), (0.77, -0.35, 1.08)), "steel_dark", root)
        grinder = B().boxp((-0.10, 0.15, 0.90), (0.20, 0.35, 0.98))
        grinder.cyl((-0.08, 0.25, 1.02), (0.22, 0.25, 1.02), 0.07, seg=24)
        part("BenchGrinder", grinder, "accent_grey", root)
        slot = (0.18, -0.12, 0.90)
    empty("PartSlot", slot, root)
    save_all(
        name,
        sidecar=dict(
            part_slot=slot, tote_centres=[(-0.45, 0.0, 0.92)], part_offsets=dims.tote_part_offsets()
        ),
    )


def pedestal():
    reset()
    root = empty("pedestal", (0, 0, 0))
    top = dims.PEDESTAL_HEIGHT
    part("BasePlate", B().boxp((-0.30, -0.30, 0.0), (0.30, 0.30, 0.025)), "steel_dark", root)
    part("Column", B().boxp((-0.18, -0.18, 0.025), (0.18, 0.18, top - 0.02)), "accent_grey", root)
    part("TopPlate", B().boxp((-0.23, -0.23, top - 0.02), (0.23, 0.23, top)), "steel", root)
    empty("Mount", (0, 0, top), root)
    save_all("pedestal", sidecar=dict(mount=[0, 0, top]))


def crate():
    reset()
    root = empty("crate", (0, 0, 0))
    runners = B()
    for x in (-0.50, 0.0, 0.50):
        runners.boxp((x - 0.05, -0.50, 0.0), (x + 0.05, 0.50, 0.10))
    part("Runners", runners, "wood", root)
    deck = B()
    for k in range(7):
        y = -0.50 + k * 0.1667
        deck.boxp((-0.60, y, 0.10), (0.60, y + 0.14, 0.14))
    part("Deck", deck, "wood", root)
    walls = B()
    walls.boxp((-0.58, -0.48, 0.14), (0.58, -0.45, 0.80))
    walls.boxp((-0.58, 0.45, 0.14), (0.58, 0.48, 0.80))
    walls.boxp((-0.58, -0.48, 0.14), (-0.55, 0.48, 0.80))
    walls.boxp((0.55, -0.48, 0.14), (0.58, 0.48, 0.80))
    part("Walls", walls, "wood", root)
    part("Foam", B().boxp((-0.54, -0.44, 0.14), (0.54, 0.44, 0.19)), "tote_grey", root)
    slots = [(-0.40 + i * 0.16, -0.30 + j * 0.15, 0.19) for j in range(5) for i in range(6)]
    save_all("crate", sidecar=dict(slots=slots))


def scrap_bin():
    reset()
    root = empty("scrap_bin", (0, 0, 0))
    legs = B()
    for x in (-0.22, 0.22):
        for y in (-0.14, 0.14):
            legs.cyl((x, y, 0.0), (x, y, 0.06), 0.03, seg=10)
    part("Feet", legs, "steel_dark", root, bevel=0.0)
    tote(root, "Bin", 0.0, 0.0, 0.06, "tote_red", size=(0.60, 0.40, 0.25))
    save_all(
        "scrap_bin",
        sidecar=dict(tote_centres=[(0.0, 0.0, 0.08)], part_offsets=dims.tote_part_offsets()),
    )


BUILDERS = {
    "rack_raw": lambda: rack(
        "rack_raw",
        dims.RACK_RAW_SIZE,
        dims.RACK_RAW_LEVELS,
        3,
        ("tote_blue", "tote_grey", "tote_blue"),
    ),
    "rack_small": lambda: rack("rack_small", dims.RACK_SMALL_SIZE, dims.RACK_SMALL_LEVELS, 2),
    "cart": cart,
    "tray_table": tray_table,
    "bench_deburr": lambda: bench("bench_deburr", False),
    "bench_pack": lambda: bench("bench_pack", True),
    "pedestal": pedestal,
    "crate": crate,
    "scrap_bin": scrap_bin,
}

if __name__ == "__main__":
    names = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else list(BUILDERS)
    for n in names:
        BUILDERS[n]()
