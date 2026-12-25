"""The four part families, blank (saw-cut stock) and machined. blender -b --python build_parts.py

Eight USD files, `part_<family>_blank` and `part_<family>_machined`. Each origin is the centre of
the part's footprint on its bottom face, so a part rests on a surface at its origin z. Sizes come
from dims.PART_SIZE.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import dims  # noqa: E402
from mc_lib import *  # noqa: E402,F403


def hole_z(b, x, y, z0, z1, r):
    b.cyl((x, y, z0), (x, y, z1), r, seg=16)


def block(size):
    sx, sy, sz = size
    return B().boxp((-sx / 2, -sy / 2, 0), (sx / 2, sy / 2, sz))


def manifold(machined):
    sx, sy, sz = dims.PART_SIZE["manifold"]
    if not machined:
        return block(dims.PART_SIZE["manifold"]), "blank_manifold", None
    cut = B()
    for ix in (-0.035, 0.0, 0.035):
        for iy in (-0.022, 0.022):
            hole_z(cut, ix, iy, sz - 0.03, sz + 0.01, 0.0075)
    cut.cyl((-sx / 2 - 0.01, 0.0, sz * 0.5), (0.0, 0.0, sz * 0.5), 0.0055, seg=14)
    cut.cyl((sx / 2 + 0.01, 0.0, sz * 0.5), (0.0, 0.0, sz * 0.5), 0.0055, seg=14)
    cut.boxp((-0.015, -0.012, sz - 0.004), (0.015, 0.012, sz + 0.01))
    return block(dims.PART_SIZE["manifold"]), "machined", cut


def bracket(machined):
    sx, sy, sz = dims.PART_SIZE["bracket"]
    if not machined:
        return block(dims.PART_SIZE["bracket"]), "blank_bracket", None
    cut = B().boxp(
        (-sx / 2 - 0.01, -sy / 2 + 0.010, 0.010), (sx / 2 + 0.01, sy / 2 + 0.01, sz + 0.01)
    )
    for ix in (-0.03, 0.03):
        hole_z(cut, ix, -sy / 2 + 0.005, -0.01, 0.02, 0.0045)
        cut.cyl((ix, -sy / 2 - 0.01, 0.03), (ix, -sy / 2 + 0.02, 0.03), 0.0045, seg=14)
    return block(dims.PART_SIZE["bracket"]), "machined", cut


def shaft(machined):
    length, d, _ = dims.PART_SIZE["shaft"]
    r, z = d / 2, d / 2  # lies on its side, axis along X
    b = B()
    if not machined:
        b.cyl((-length / 2, 0, z), (length / 2, 0, z), r, seg=28)
        return b, "blank_shaft", None
    segs = [
        (-length / 2, -0.055, r),
        (-0.055, -0.052, r * 0.82),
        (-0.052, 0.040, r * 0.74),
        (0.040, 0.043, r * 0.86),
        (0.043, length / 2, r * 0.56),
    ]
    for x0, x1, rr in segs:
        b.cyl((x0, 0, z), (x1, 0, z), rr, seg=28)
    return b, "machined", None


def valve_body(machined):
    sx, sy, sz = dims.PART_SIZE["valve_body"]
    if not machined:
        return block(dims.PART_SIZE["valve_body"]), "blank_valve_body", None
    cut = B().cyl((-sx / 2 - 0.01, 0, sz * 0.5), (sx / 2 + 0.01, 0, sz * 0.5), 0.012, seg=24)
    for ix in (-0.028, 0.028):
        for iy in (-0.022, 0.022):
            hole_z(cut, ix, iy, sz - 0.025, sz + 0.01, 0.0065)
    cut.boxp((-0.02, -0.03, sz - 0.003), (0.02, 0.03, sz + 0.01))
    return block(dims.PART_SIZE["valve_body"]), "machined", cut


FAMILIES = {"manifold": manifold, "bracket": bracket, "shaft": shaft, "valve_body": valve_body}


def build(family, machined):
    name = f"part_{family}_{'machined' if machined else 'blank'}"
    reset()
    root = empty(name, (0, 0, 0))
    geometry, material, cut = FAMILIES[family](machined)
    part(
        f"{name}_body",
        geometry,
        material,
        root,
        bevel=0.002 if family != "shaft" else 0.0005,
        cut=cut,
    )
    save_all(name, sidecar=dict(size=dims.PART_SIZE[family]), strict_audit=False)


if __name__ == "__main__":
    for fam in FAMILIES:
        for machined in (False, True):
            build(fam, machined)
