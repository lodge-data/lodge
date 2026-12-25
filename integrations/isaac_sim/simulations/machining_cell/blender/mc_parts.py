"""Sub-assemblies shared by the machine generators: sliding doors, stack light, control console."""

from mc_lib import *  # noqa: F403


def sliding_doors(root, x_left, x_right, z0, z1, y_front, frame_key="accent_grey"):
    """Two bi-parting doors closed at x = 0, hanging in front of the fixed panels at y_front.

    The left door spans x_left..0 and the right door 0..x_right (x_left < 0 < x_right). The scene
    slides each outward by the door travel. Returns {"L": pivot, "R": pivot}.
    """
    pivots = {}
    for side in ("L", "R"):
        pv = empty(f"Door_{side}", (0, 0, 0), root)
        pivots[side] = pv
        x_out, x_in = (x_left, 0.0) if side == "L" else (0.0, x_right)
        y0, y1 = y_front - 0.04, y_front
        frame = B()
        frame.boxp((x_out, y0, z0), (x_in, y1, z0 + 0.06))
        frame.boxp((x_out, y0, z1 - 0.04), (x_in, y1, z1))
        frame.boxp((x_out, y0, z0), (x_out + 0.04, y1, z1))
        frame.boxp((x_in - 0.04, y0, z0), (x_in, y1, z1))
        part(f"Door{side}_Frame", frame, frame_key, pv, bevel=0.003)
        glass = B().boxp(
            (x_out + 0.04, y0 + 0.012, z0 + 0.06), (x_in - 0.04, y1 - 0.012, z1 - 0.04)
        )
        part(f"Door{side}_Glass", glass, "glass", pv, bevel=0.0)
        gasket = B()
        gx0, gx1, gz0, gz1 = x_out + 0.04, x_in - 0.04, z0 + 0.06, z1 - 0.04
        ym = (y0 + y1) / 2
        gasket.boxp((gx0, ym - 0.008, gz0), (gx1, ym + 0.008, gz0 + 0.012))
        gasket.boxp((gx0, ym - 0.008, gz1 - 0.012), (gx1, ym + 0.008, gz1))
        gasket.boxp((gx0, ym - 0.008, gz0), (gx0 + 0.012, ym + 0.008, gz1))
        gasket.boxp((gx1 - 0.012, ym - 0.008, gz0), (gx1, ym + 0.008, gz1))
        part(f"Door{side}_Gasket", gasket, "rubber", pv, bevel=0.0)
        hx = -0.02 if side == "L" else 0.02  # on the centre stile where the doors meet
        zm = (z0 + z1) / 2
        handle = B()
        for z in (zm - 0.2, zm + 0.2):
            handle.cyl((hx, y0, z), (hx, y0 - 0.04, z), 0.008, seg=10)
        handle.cyl((hx, y0 - 0.04, zm - 0.25), (hx, y0 - 0.04, zm + 0.25), 0.011, seg=12)
        part(f"Door{side}_Handle", handle, "chrome", pv, bevel=0.0)
    return pivots


def stack_light(root, x, y, z0, pole_len=0.62):
    """Four-lens signal tower on z0 (a roof). Lenses are Lamp_G, Lamp_A, Lamp_R and Lamp_B."""
    part(
        "StackPole",
        B().cyl((x, y, z0), (x, y, z0 + pole_len), 0.02, seg=12),
        "steel",
        root,
        bevel=0.0,
    )
    zb = z0 + 0.19
    part("StackBase", B().cyl((x, y, zb), (x, y, zb + 0.04), 0.055), "black", root)
    for k, (name, key) in enumerate(
        (
            ("Lamp_G", "lamp_off_green"),
            ("Lamp_A", "lamp_off_amber"),
            ("Lamp_R", "lamp_off_red"),
            ("Lamp_B", "lamp_off_blue"),
        )
    ):
        lo = zb + 0.04 + k * 0.08
        part(name, B().cyl((x, y, lo), (x, y, lo + 0.08), 0.05, seg=24), key, root, bevel=0.0)
    top = zb + 0.04 + 4 * 0.08
    part("StackCap", B().cyl((x, y, top), (x, y, top + 0.03), 0.055), "black", root)
    return top + 0.03


def console(root, x_side, y_face, z_mid, direction=1):
    """Swing-arm control console fixed to a side panel at x_side, facing -Y at y_face.

    direction +1 puts the console outward on +X, -1 on -X.
    """
    d = direction
    x_a, x_b = sorted((x_side + d * 0.07, x_side + d * 0.67))
    arm = B().boxp(
        (x_side, y_face + 0.12, z_mid + 0.05), (x_side + d * 0.18, y_face + 0.26, z_mid + 0.13)
    )
    part("Arm", arm, "steel_dark", root)
    part(
        "Console",
        B().boxp((x_a, y_face, z_mid - 0.35), (x_b, y_face + 0.14, z_mid + 0.20)),
        "enclosure_dark",
        root,
    )
    sx0, sx1 = sorted((x_a + d * 0.08, x_a + d * 0.52))
    part(
        "Screen",
        B().boxp((sx0, y_face - 0.005, z_mid + 0.00), (sx1, y_face, z_mid + 0.17)),
        "screen",
        root,
        bevel=0.0,
    )
    kx0, kx1 = sorted((x_a + d * 0.04, x_a + d * 0.56))
    part(
        "Keypad",
        B().boxp((kx0, y_face - 0.01, z_mid - 0.33), (kx1, y_face, z_mid - 0.13)),
        "panel_grey",
        root,
    )
    keys = B()
    for row in range(3):
        for col in range(9):
            x = x_a + d * (0.07 + col * 0.055)
            z = z_mid - 0.31 + row * 0.055
            keys.boxp((x, y_face - 0.015, z), (x + d * 0.04, y_face - 0.01, z + 0.04))
    part("Keys", keys, "enclosure", root, bevel=0.0)
    ex = x_a + d * 0.50
    part(
        "EStopBase",
        B().cyl(
            (ex, y_face - 0.01, z_mid - 0.20), (ex, y_face - 0.02, z_mid - 0.20), 0.035, seg=16
        ),
        "yellow",
        root,
    )
    part(
        "EStop",
        B().cyl(
            (ex, y_face - 0.02, z_mid - 0.20), (ex, y_face - 0.05, z_mid - 0.20), 0.025, seg=16
        ),
        "red",
        root,
    )
    gx = x_a + d * 0.40
    part(
        "StartBtn",
        B().cyl((gx, y_face - 0.01, z_mid - 0.20), (gx, y_face - 0.03, z_mid - 0.20), 0.02, seg=14),
        "green",
        root,
    )


def louvres(root, x_face, y0, y1, z0, count=8, direction=1):
    b = B()
    for k in range(count):
        z = z0 + k * 0.05
        b.boxp((x_face, y0, z), (x_face + direction * 0.02, y1, z + 0.012))
    part("Louvres", b, "enclosure_dark", root, bevel=0.0)


# --------------------------------------------------------------------------------------------------
# detail: sheet-metal seams, bolts, grime, cable trays, way covers, chip handling
# --------------------------------------------------------------------------------------------------
import random  # noqa: E402


def _on_plane(plane, a, b, at):
    """World point for in-plane coordinates (a, b) on a face: 'xz' faces +-Y, 'yz' faces +-X."""
    return (a, at, b) if plane == "xz" else (at, a, b)


def face_seams(root, name, plane, a0, a1, b0, b1, at, outward, vs=(), hs=(), bolt_pitch=0.30):
    """Recessed-look panel seams (thin dark strips) and a row of bolt heads along a face's edge."""
    t = 0.004 * outward
    seams = B()
    for v in vs:
        seams.boxp(_on_plane(plane, v - 0.003, b0, at), _on_plane(plane, v + 0.003, b1, at + t))
    for h in hs:
        seams.boxp(_on_plane(plane, a0, h - 0.003, at), _on_plane(plane, a1, h + 0.003, at + t))
    if vs or hs:
        part(f"{name}_Seams", seams, "enclosure_dark", root, bevel=0.0)
    bolts = B()
    inset = 0.035
    lines = [
        (a0 + inset, b0 + inset, a1 - inset, b0 + inset),
        (a0 + inset, b1 - inset, a1 - inset, b1 - inset),
    ]
    for x0, z0, x1, z1 in lines:
        count = max(2, int((x1 - x0) / bolt_pitch))
        for k in range(count + 1):
            a = x0 + (x1 - x0) * k / count
            p0 = _on_plane(plane, a, z0, at)
            p1 = _on_plane(plane, a, z0, at + 0.009 * outward)
            bolts.cyl(p0, p1, 0.0065, seg=8)
    part(f"{name}_Bolts", bolts, "steel", root, bevel=0.0)


def grime_bands(root, name, plane, a0, a1, at, outward, z0, heights=(0.05, 0.06, 0.07)):
    """Dirt and coolant film gathering toward the floor: three translucent bands."""
    z = z0
    for key, h in zip(("grime_a", "grime_b", "grime_c"), heights):
        t0, t1 = at + 0.0008 * outward, at + 0.0022 * outward
        part(
            f"{name}_{key}",
            B().boxp(_on_plane(plane, a0, z, t0), _on_plane(plane, a1, z + h, t1)),
            key,
            root,
            bevel=0.0,
        )
        z += h


def oil_streaks(root, name, plane, a0, a1, z0, z1, at, outward, seed, count=5):
    rng = random.Random(seed)
    b = B()
    for _ in range(count):
        a = rng.uniform(a0, a1)
        w = rng.uniform(0.008, 0.028)
        length = rng.uniform(0.12, 0.42)
        top = rng.uniform(z0 + length, z1)
        b.boxp(
            _on_plane(plane, a - w / 2, top - length, at + 0.0025 * outward),
            _on_plane(plane, a + w / 2, top, at + 0.0042 * outward),
        )
    part(f"{name}_Streaks", b, "oil_streak", root, bevel=0.0)


def hazard_strip(root, name, x0, x1, y, z0, z1, outward, seg=0.08):
    yellow, black = B(), B()
    n = int(round((x1 - x0) / seg))
    for k in range(n):
        target = yellow if k % 2 == 0 else black
        target.boxp((x0 + k * seg, y, z0), (x0 + (k + 1) * seg, y + 0.003 * outward, z1))
    part(f"{name}_HazardY", yellow, "yellow", root, bevel=0.0)
    part(f"{name}_HazardK", black, "hazard_black", root, bevel=0.0)


def cable_tray(root, name, p0, p1, width=0.20, depth=0.05, cables=3):
    """Open steel channel carrying cables, between two points that differ along X or Y."""
    p0, p1 = V(p0), V(p1)
    along_x = abs(p1.x - p0.x) >= abs(p1.y - p0.y)
    w = width / 2
    lo = V((min(p0.x, p1.x), min(p0.y, p1.y), p0.z))
    hi = V((max(p0.x, p1.x), max(p0.y, p1.y), p0.z))
    if along_x:
        lo.y, hi.y = p0.y - w, p0.y + w
    else:
        lo.x, hi.x = p0.x - w, p0.x + w
    tray = B()
    tray.boxp(lo, (hi.x, hi.y, p0.z + 0.004))
    if along_x:
        tray.boxp((lo.x, lo.y, p0.z), (hi.x, lo.y + 0.004, p0.z + depth))
        tray.boxp((lo.x, hi.y - 0.004, p0.z), (hi.x, hi.y, p0.z + depth))
    else:
        tray.boxp((lo.x, lo.y, p0.z), (lo.x + 0.004, hi.y, p0.z + depth))
        tray.boxp((hi.x - 0.004, lo.y, p0.z), (hi.x, hi.y, p0.z + depth))
    part(f"{name}_Tray", tray, "galv", root, bevel=0.0)
    wires = B()
    for k in range(cables):
        off = (k - (cables - 1) / 2) * (width - 0.06) / max(cables, 1)
        z = p0.z + 0.004 + 0.012
        if along_x:
            wires.cyl((lo.x, p0.y + off, z), (hi.x, p0.y + off, z), 0.011, seg=8)
        else:
            wires.cyl((p0.x + off, lo.y, z), (p0.x + off, hi.y, z), 0.011, seg=8)
    part(
        f"{name}_Cables",
        wires,
        "cable_black" if "cable_black" in MATS else "black",
        root,
        bevel=0.0,
    )


def conduit(root, name, pts, r=0.014, key="conduit_orange"):
    b = B()
    for p, q in zip(pts[:-1], pts[1:]):
        b.cyl(p, q, r, seg=10)
        b.sphere(q, r * 1.05, seg=8)
    part(name, b, key, root, bevel=0.0)


def bellows(root, name, x, y, z0, z1, w, d, pitch=0.026):
    """Accordion way cover standing between z0 and z1: ribs on a thin core."""
    core = B().boxp((x - w * 0.42, y - d * 0.42, z0), (x + w * 0.42, y + d * 0.42, z1))
    part(f"{name}_Core", core, "bellows", root, bevel=0.0)
    ribs = B()
    n = int((z1 - z0) / pitch)
    for k in range(n + 1):
        z = z0 + k * (z1 - z0) / n
        ribs.boxp((x - w / 2, y - d / 2, z - 0.006), (x + w / 2, y + d / 2, z + 0.006))
    part(f"{name}_Ribs", ribs, "bellows", root, bevel=0.001)


def telescopic_cover(root, name, x, w, y_start, direction, z, count=5, step=0.13, thick=0.012):
    """Stepped stainless plates of a telescopic way cover, each overlapping the next."""
    b = B()
    for k in range(count):
        y0 = y_start + direction * k * step
        y1 = y0 + direction * (step + 0.03)
        b.boxp(
            (x - w / 2 + 0.008 * k, min(y0, y1), z + 0.004 * k),
            (x + w / 2 - 0.008 * k, max(y0, y1), z + 0.004 * k + thick),
        )
    part(name, b, "brushed", root, bevel=0.0015)


def chip_conveyor(root, name, x_side, y_c, width, d=1, z_foot=0.12, run=0.95, rise=0.85):
    """Hinged-belt chip conveyor leaving a machine side at x_side toward +x (d=1) or -x (d=-1)."""
    pts = [
        (0.0, z_foot),
        (0.0, z_foot + 0.20),
        (run * 0.58, z_foot + rise),
        (run, z_foot + rise),
        (run, z_foot + rise - 0.16),
        (run * 0.66, z_foot + rise - 0.16),
        (0.22, z_foot),
    ]
    y0 = y_c + d * width / 2
    body = B().prism((x_side, y0, 0.0), (d, 0, 0), (0, 0, 1), pts, 0.0, width)
    part(f"{name}_Body", body, "steel_dark", root, bevel=0.003)
    theta = math.degrees(math.atan2(rise - 0.20, run * 0.58))
    cleats = B()
    n = 9
    for k in range(n):
        t = (k + 0.5) / n
        px = x_side + d * (0.04 + (run * 0.58 - 0.04) * t)
        pz = z_foot + 0.20 + (rise - 0.20) * t + 0.012
        cleats.box((px, y_c, pz), (0.035, width - 0.06, 0.012), rot=roty(-d * theta))
    top = B().boxp(
        (x_side + d * run * 0.58, y_c - width / 2, z_foot + rise),
        (x_side + d * run, y_c + width / 2, z_foot + rise + 0.012),
    )
    part(f"{name}_Cleats", cleats, "brushed", root, bevel=0.0)
    part(f"{name}_Head", top, "brushed", root, bevel=0.0)
    legs = B()
    for fx in (0.45, 0.9):
        for fy in (-1, 1):
            legs.boxp(
                (x_side + d * fx * run - 0.02, y_c + fy * (width / 2 - 0.02) - 0.02, 0.0),
                (
                    x_side + d * fx * run + 0.02,
                    y_c + fy * (width / 2 - 0.02) + 0.02,
                    z_foot + 0.55 if fx < 0.6 else z_foot + rise - 0.16,
                ),
            )
    part(f"{name}_Legs", legs, "steel_dark", root, bevel=0.0)


def chip_bin(root, name, x, y, w=0.6, dpt=0.5, h=0.45, pile=True, seed=3):
    b = B()
    b.boxp((x - w / 2, y - dpt / 2, 0.08), (x + w / 2, y + dpt / 2, 0.11))
    b.boxp((x - w / 2, y - dpt / 2, 0.08), (x + w / 2, y - dpt / 2 + 0.012, h))
    b.boxp((x - w / 2, y + dpt / 2 - 0.012, 0.08), (x + w / 2, y + dpt / 2, h))
    b.boxp((x - w / 2, y - dpt / 2, 0.08), (x - w / 2 + 0.012, y + dpt / 2, h))
    b.boxp((x + w / 2 - 0.012, y - dpt / 2, 0.08), (x + w / 2, y + dpt / 2, h))
    part(f"{name}_Bin", b, "steel_dark", root, bevel=0.003)
    wheels = B()
    for sx in (-1, 1):
        for sy in (-1, 1):
            wheels.cyl(
                (x + sx * (w / 2 - 0.07), y + sy * (dpt / 2 - 0.07) - 0.015, 0.045),
                (x + sx * (w / 2 - 0.07), y + sy * (dpt / 2 - 0.07) + 0.015, 0.045),
                0.045,
                seg=12,
            )
    part(f"{name}_Wheels", wheels, "rubber", root, bevel=0.0)
    if pile:
        rng = random.Random(seed)
        chips = B()
        for _ in range(26):
            cx, cy = (
                x + rng.uniform(-w / 2 + 0.06, w / 2 - 0.06),
                y + rng.uniform(-dpt / 2 + 0.06, dpt / 2 - 0.06),
            )
            cz = 0.11
            chips.box(
                (cx, cy, cz + 0.02),
                (rng.uniform(0.03, 0.08), rng.uniform(0.02, 0.05), 0.04),
                rot=rotz(rng.uniform(0, 180)),
            )
        part(f"{name}_Chips", chips, "chips", root, bevel=0.0)
