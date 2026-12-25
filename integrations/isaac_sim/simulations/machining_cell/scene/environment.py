"""The shop envelope: floor, walls, steel, roof, daylight, high-bay lights, signs, dressing. Isaac only.

World frame as in layout.py. The machine row stands against the back wall (y = WALL_Y), the east wing
holds the finishing benches, the west end the raw stock racks. Textures are generated procedurally
(`textures.py`), signs carry generic words only.
"""

from __future__ import annotations

import random
from pathlib import Path

from pxr import Gf, UsdGeom, UsdLux

from scene import layout
from scene.textures import build_all, epoxy_zone
from scene.usd_util import (
    SimpleMaterial,
    TexturedMaterial,
    add_box,
    add_quad,
    add_rect_light,
)

X0, X1 = -14.0, 17.4
WALL_Y, FRONT_Y = 3.3, -11.0
CEIL_Z = 7.7
COLUMN_X = (-12.0, -4.0, 4.0, 12.0)
HIGH_BAY_Z = 6.4


def _floor_quad(stage, path, x0, y0, x1, y1, z, repeat, material):
    return add_quad(
        stage, path, [(x0, y0, z), (x1, y0, z), (x1, y1, z), (x0, y1, z)], repeat, material
    )


def _wall_quad(stage, path, a, b, z0, z1, repeat, material):
    """A vertical quad from floor point a to floor point b, facing the room."""
    return add_quad(
        stage,
        path,
        [(a[0], a[1], z0), (b[0], b[1], z0), (b[0], b[1], z1), (a[0], a[1], z1)],
        repeat,
        material,
    )


def build_shell(h, tex: dict[str, Path]) -> None:
    stage = h.stage
    UsdGeom.Xform.Define(stage, "/World/Room")
    floor = TexturedMaterial(stage, "/World/Looks/FloorConcrete", str(tex["concrete"]), rough=0.5)
    wall = TexturedMaterial(stage, "/World/Looks/WallPanel", str(tex["wall"]), rough=0.7)
    block = SimpleMaterial(stage, "/World/Looks/WallBlock", (0.30, 0.31, 0.32), rough=0.85)
    steel = SimpleMaterial(
        stage, "/World/Looks/SteelBeam", (0.10, 0.13, 0.17), rough=0.55, metal=0.6
    )
    yellow = SimpleMaterial(stage, "/World/Looks/SafetyYellow", (0.85, 0.62, 0.03), rough=0.5)
    ceil = SimpleMaterial(stage, "/World/Looks/Ceiling", (0.34, 0.35, 0.36), rough=0.9)
    w, d = X1 - X0, WALL_Y - FRONT_Y
    _floor_quad(stage, "/World/Room/Floor", X0, FRONT_Y, X1, WALL_Y, 0.0, (w / 2.5, d / 2.5), floor)
    # painted epoxy zone under the machine row: one texture carrying mottling, stains and scuffs
    rng = random.Random(4)
    zone = (-11.2, -3.2, 13.6, WALL_Y - 0.4)
    spots = [
        (
            p.x + rng.uniform(-0.8, 0.8),
            p.y - 1.4 + rng.uniform(-0.3, 0.2),
            rng.uniform(0.35, 0.8),
            rng.uniform(0.55, 1.0),
        )
        for p in layout.MACHINES.values()
    ] + [
        (
            rng.uniform(-9, 12),
            rng.uniform(-2.8, -0.4),
            rng.uniform(0.25, 0.6),
            rng.uniform(0.5, 1.0),
        )
        for _ in range(10)
    ]
    epoxy_png = tex["concrete"].parent / "epoxy_zone.png"
    epoxy_zone(epoxy_png, zone[0], zone[2], zone[1], zone[3], spots)
    epoxy = TexturedMaterial(stage, "/World/Looks/EpoxyZone", str(epoxy_png), rough=0.3)
    _floor_quad(
        stage, "/World/Room/CellZone", zone[0], zone[1], zone[2], zone[3], 0.002, (1, 1), epoxy
    )
    for k, (cx, cy, sx, sy) in enumerate(
        [
            (1.2, -3.2, 24.8, 0.12),
            (1.2, WALL_Y - 0.4, 24.8, 0.12),
            (-11.2, -0.0, 0.12, 6.5),
            (13.6, 0.0, 0.12, 6.5),
        ]
    ):
        add_box(stage, f"/World/Room/ZoneLine{k}", (cx, cy, 0.004), (sx, sy, 0.006), yellow)
    # walls: concrete block dado, corrugated panel above
    for name, a, b in (
        ("Back", (X0, WALL_Y), (X1, WALL_Y)),
        ("East", (X1, WALL_Y), (X1, FRONT_Y)),
        ("Front", (X1, FRONT_Y), (X0, FRONT_Y)),
        ("West", (X0, FRONT_Y), (X0, WALL_Y)),
    ):
        length = ((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5
        _wall_quad(stage, f"/World/Room/{name}Dado", a, b, 0.0, 1.3, (1, 1), block)
        _wall_quad(stage, f"/World/Room/{name}Wall", a, b, 1.3, CEIL_Z, (length / 3.0, 2.0), wall)
    add_box(
        stage,
        "/World/Room/Ceiling",
        ((X0 + X1) / 2, (WALL_Y + FRONT_Y) / 2, CEIL_Z + 0.1),
        (w, d, 0.2),
        ceil,
    )
    # structural steel
    for i, x in enumerate(COLUMN_X):
        _column(stage, f"/World/Room/Column{i}", x, WALL_Y - 0.35, steel, yellow)
    for i, y in enumerate((WALL_Y - 0.9, -2.5, -7.5, -12.5)):
        add_box(
            stage, f"/World/Room/Truss{i}", ((X0 + X1) / 2, y, CEIL_Z - 0.35), (w, 0.22, 0.6), steel
        )
    for i in range(9):
        x = X0 + 1.5 + i * 4.0
        add_box(
            stage,
            f"/World/Room/Purlin{i}",
            (x, (WALL_Y + FRONT_Y) / 2, CEIL_Z - 0.12),
            (0.12, d, 0.22),
            steel,
        )


def _column(stage, path, x, y, steel, yellow):
    add_box(stage, f"{path}/Web", (x, y, CEIL_Z / 2), (0.03, 0.30, CEIL_Z), steel)
    for s in (-1, 1):
        add_box(
            stage,
            f"{path}/Flange{0 if s < 0 else 1}",
            (x, y + s * 0.15, CEIL_Z / 2),
            (0.30, 0.03, CEIL_Z),
            steel,
        )
    add_box(stage, f"{path}/Base", (x, y, 0.02), (0.55, 0.55, 0.04), steel)
    add_box(stage, f"{path}/Guard", (x, y, 0.55), (0.46, 0.46, 1.1), yellow)


def build_lighting(h, tex: dict[str, Path]) -> None:
    stage, scale = h.stage, h.light_scale
    UsdGeom.Xform.Define(stage, "/World/Lights")
    dome = UsdLux.DomeLight.Define(stage, "/World/Lights/Fill")
    dome.CreateIntensityAttr(110.0 * scale)
    from common import ROOT

    dome.CreateTextureFileAttr(
        f"{ROOT}/NVIDIA/Assets/ArchVis/Industrial/Stages/HDRI/CloudyDay_04_04.hdr"
    )
    skylight = SimpleMaterial(
        stage, "/World/Looks/Skylight", (0.8, 0.88, 0.95), rough=0.5, emissive=(0.8, 0.9, 1.0)
    )
    fixture = SimpleMaterial(
        stage, "/World/Looks/HighBay", (0.85, 0.85, 0.82), rough=0.4, emissive=(0.8, 0.78, 0.7)
    )
    dark = SimpleMaterial(stage, "/World/Looks/FixtureHousing", (0.05, 0.05, 0.06), rough=0.5)
    n = 0
    for x in (-9.0, -1.0, 7.0, 15.0):
        for y in (-0.5, -6.0, -11.0):
            add_box(
                stage,
                f"/World/Room/Skylight{n}",
                (x, y, CEIL_Z - 0.005),
                (3.2, 1.8, 0.01),
                skylight,
            )
            add_rect_light(
                stage,
                f"/World/Lights/Sky{n}",
                (x, y, CEIL_Z - 0.1),
                3.2,
                1.8,
                9000.0 * scale,
                6200.0,
            )
            n += 1
    m = 0
    for x in range(-13, 17, 4):
        for y in (1.0, -3.5, -8.0):
            for ri, rod in enumerate((-0.45, 0.45)):
                add_box(
                    stage,
                    f"/World/Room/Rod{m}_{ri}",
                    (x + rod, y, (HIGH_BAY_Z + CEIL_Z) / 2),
                    (0.02, 0.02, CEIL_Z - HIGH_BAY_Z),
                    dark,
                )
            add_box(stage, f"/World/Room/Bay{m}", (x, y, HIGH_BAY_Z), (1.3, 0.36, 0.09), dark)
            add_box(
                stage,
                f"/World/Room/BayLens{m}",
                (x, y, HIGH_BAY_Z - 0.05),
                (1.2, 0.30, 0.012),
                fixture,
            )
            add_rect_light(
                stage,
                f"/World/Lights/Bay{m}",
                (x, y, HIGH_BAY_Z - 0.08),
                1.2,
                0.3,
                26000.0 * scale,
                4300.0,
            )
            m += 1
    # daylight through the west wall
    mull = SimpleMaterial(stage, "/World/Looks/Mullion", (0.07, 0.08, 0.09), rough=0.5, metal=0.4)
    for i, y in enumerate((-11.0, -7.0, -3.0, 0.4)):
        add_box(stage, f"/World/Room/Window{i}", (X0 + 0.02, y, 4.0), (0.02, 2.4, 1.5), skylight)
        for k in range(4):
            add_box(
                stage,
                f"/World/Room/Mull{i}_{k}",
                (X0 + 0.06, y - 1.2 + k * 0.8, 4.0),
                (0.06, 0.05, 1.56),
                mull,
            )
        add_box(stage, f"/World/Room/MullH{i}", (X0 + 0.06, y, 4.0), (0.06, 2.46, 0.05), mull)
        lamp = add_rect_light(
            stage, f"/World/Lights/Win{i}", (X0 + 0.2, y, 4.0), 2.4, 1.5, 11000.0 * scale, 6500.0
        )
        UsdGeom.Xformable(lamp.GetPrim()).AddRotateYOp().Set(-90.0)


def build_walls_dressing(h, tex: dict[str, Path]) -> None:
    stage = h.stage
    grey = SimpleMaterial(stage, "/World/Looks/PanelGrey", (0.40, 0.42, 0.44), rough=0.5, metal=0.2)
    dark = SimpleMaterial(stage, "/World/Looks/TrayDark", (0.18, 0.2, 0.22), rough=0.5, metal=0.7)
    air = SimpleMaterial(stage, "/World/Looks/AirLine", (0.05, 0.25, 0.65), rough=0.4, metal=0.3)
    cable = SimpleMaterial(stage, "/World/Looks/Cable", (0.02, 0.02, 0.02), rough=0.6)
    yellow = SimpleMaterial(stage, "/World/Looks/WallYellow", (0.85, 0.62, 0.03), rough=0.5)
    # cable tray and compressed-air line along the back wall
    y = WALL_Y - 0.08
    add_box(stage, "/World/Room/CableTray", ((X0 + X1) / 2, y, 3.9), (X1 - X0, 0.30, 0.04), dark)
    add_box(
        stage,
        "/World/Room/CableTrayLip",
        ((X0 + X1) / 2, y - 0.14, 3.97),
        (X1 - X0, 0.03, 0.12),
        dark,
    )
    for k in range(3):
        add_box(
            stage,
            f"/World/Room/Cable{k}",
            ((X0 + X1) / 2, y + (k - 1) * 0.07, 3.95),
            (X1 - X0, 0.035, 0.035),
            cable,
        )
    pipe = UsdGeom.Cylinder.Define(stage, "/World/Room/AirMain")
    pipe.CreateRadiusAttr(0.05)
    pipe.CreateHeightAttr(X1 - X0)
    pipe.CreateAxisAttr("X")
    pipe.AddTranslateOp().Set(Gf.Vec3d((X0 + X1) / 2, WALL_Y - 0.12, 3.3))
    air.bind(pipe.GetPrim())
    for k, x in enumerate((-8.5, -0.5, 8.0, 14.0)):  # drops down to the machines
        add_box(stage, f"/World/Room/AirDrop{k}", (x, WALL_Y - 0.12, 1.7), (0.045, 0.045, 3.2), air)
    # electrical panels and a switchgear cabinet on the wall
    for k, x in enumerate((-7.0, 2.2, 9.2)):
        add_box(stage, f"/World/Room/Panel{k}", (x, WALL_Y - 0.14, 1.5), (0.9, 0.26, 1.2), grey)
        add_box(
            stage, f"/World/Room/PanelDoor{k}", (x, WALL_Y - 0.275, 1.5), (0.82, 0.01, 1.12), dark
        )
        add_box(
            stage,
            f"/World/Room/PanelStripe{k}",
            (x, WALL_Y - 0.28, 2.15),
            (0.9, 0.01, 0.08),
            yellow,
        )
    # signs (generic words only)
    signs = [
        ("sign_cell", (-2.2, 4.4), 2.4),
        ("sign_ppe", (1.6, 4.4), 1.5),
        ("sign_aisle", (-5.0, 4.4), 1.5),
        ("sign_quality", (10.8, 4.4), 1.8),
        ("sign_exit", (-14.0, 5.2), 1.0),
        ("sign_firstaid", (7.0, 3.2), 1.0),
    ]
    for k, (name, (x, z), width) in enumerate(signs):
        mat = TexturedMaterial(stage, f"/World/Looks/{name}", str(tex[name]), rough=0.5)
        height = width * 0.5
        add_quad(
            stage,
            f"/World/Room/Sign{k}",
            [
                (x - width / 2, WALL_Y - 0.01, z - height / 2),
                (x + width / 2, WALL_Y - 0.01, z - height / 2),
                (x + width / 2, WALL_Y - 0.01, z + height / 2),
                (x - width / 2, WALL_Y - 0.01, z + height / 2),
            ],
            (1, 1),
            mat,
        )


def build_cell_fence(h) -> None:
    """Perimeter guarding for the cobot: fixed mesh panels each side, a light curtain across the front."""
    stage = h.stage
    UsdGeom.Xform.Define(stage, "/World/Fence")
    yellow = SimpleMaterial(stage, "/World/Looks/FenceYellow", (0.85, 0.62, 0.03), rough=0.45)
    mesh = SimpleMaterial(
        stage, "/World/Looks/FenceMesh", (0.5, 0.55, 0.6), rough=0.5, metal=0.8, opacity=0.28
    )
    red = SimpleMaterial(
        stage,
        "/World/Looks/CurtainEmitter",
        (0.9, 0.05, 0.03),
        rough=0.4,
        emissive=(0.8, 0.04, 0.02),
    )
    bx, by = layout.ROBOT_BASE_XY
    left, right, front = bx - 1.55, bx + 1.45, -1.3
    segments = [
        ((left, front), (left, -0.05)),
        ((right, front), (right, -0.05)),
        ((left, front), (bx - 0.75, front)),
        ((bx + 0.75, front), (right, front)),
    ]
    posts = {pt for seg in segments for pt in seg}
    for k, (x, y) in enumerate(sorted(posts)):
        add_box(stage, f"/World/Fence/Post{k}", (x, y, 0.65), (0.08, 0.08, 1.3), yellow)
    for k, ((ax, ay), (cx, cy)) in enumerate(segments):
        mid = ((ax + cx) / 2, (ay + cy) / 2)
        size = (abs(cx - ax) or 0.04, abs(cy - ay) or 0.04)
        for r, z in enumerate((0.25, 0.65, 1.05, 1.28)):  # open rails: the robot stays visible
            add_box(
                stage,
                f"/World/Fence/Rail{k}_{r}",
                (mid[0], mid[1], z),
                (size[0], size[1], 0.035 if r else 0.12),
                yellow if r > 1 else mesh,
            )
    # light curtain in the opening
    for k, x in enumerate((bx - 0.75, bx + 0.75)):
        add_box(stage, f"/World/Fence/CurtainPost{k}", (x, front, 0.7), (0.07, 0.07, 1.4), red)
    for k in range(6):  # emitter lenses down the posts
        for x in (bx - 0.75, bx + 0.75):
            add_box(
                stage,
                f"/World/Fence/Lens{k}_{int(x * 10) % 1000}",
                (x, front - 0.04, 0.3 + k * 0.2),
                (0.03, 0.01, 0.03),
                red,
            )


def build_dressing(h) -> None:
    """NVIDIA SimReady props: racking, pallets, drums, extinguishers, a parked forklift."""
    from common import DTWIN, SIMREADY

    ship = f"{DTWIN}/Shipping"

    kit = h.kit
    UsdGeom.Xform.Define(h.stage, "/World/Dressing")
    props = [
        (
            "RackA",
            f"{SIMREADY}/Warehouse/Racks/Storage_System_Heavy_Duty_D01/sm_storageSystem_rack_heavyDuty_d01_01.usd",
            (-14.2, -5.0),
            90.0,
        ),
        (
            "RackB",
            f"{SIMREADY}/Warehouse/Racks/Storage_System_Heavy_Duty_D01/sm_storageSystem_rack_heavyDuty_d01_01.usd",
            (-14.2, -8.0),
            90.0,
        ),
        (
            "Ext0",
            f"{SIMREADY}/Safety/Fire_Protection_Extinguisher_Portable_A01/sm_fireProtection_extinguisher_portable_a01_01.usd",
            (3.6, WALL_Y - 0.5),
            180.0,
        ),
        (
            "Ext1",
            f"{SIMREADY}/Safety/Fire_Protection_Extinguisher_Portable_A01/sm_fireProtection_extinguisher_portable_a01_01.usd",
            (-4.4, WALL_Y - 0.5),
            180.0,
        ),
        (
            "Hse",
            f"{SIMREADY}/Safety/HSE_Information_Board_A01/sm_safetyBoard_hseInformation_a01_01.usd",
            (-9.0, WALL_Y - 0.1),
            180.0,
        ),
        (
            "Power",
            f"{SIMREADY}/Equipment/Electrical_Main_Terminal_A01/sm_electrical_main_terminal_a01_01.usd",
            (13.6, WALL_Y - 0.3),
            180.0,
        ),
        ("Drum0", f"{DTWIN}/Storage/Drums/Steel_A/SteelDrum_A01_PR_NVD_01.usd", (16.6, 2.3), 0.0),
        ("Drum1", f"{DTWIN}/Storage/Drums/Steel_A/SteelDrum_A01_PR_NVD_01.usd", (16.6, 1.6), 0.0),
        (
            "Compressor",
            f"{DTWIN}/Equipment/Compressors/AirVertical_A/AirCompressorVertical_A01_01.usd",
            (15.8, 0.6),
            90.0,
        ),
        (
            "Fork",
            f"{DTWIN}/Equipment/Forklifts/Forklift_A/Forklift_A01_PR_V_NVD_01.usd",
            (-12.5, -11.8),
            60.0,
        ),
        (
            "PalletTruck",
            f"{DTWIN}/Equipment/Pallet_Trucks/Heavy_Duty_A/HeavyDutyPalletTruck_A01_PR_NVD_01.usd",
            (-11.0, -3.5),
            20.0,
        ),
        (
            "Pallet0",
            f"{DTWIN}/Shipping/Pallets/Wood/Block_A/BlockPallet_A01_PR_NVD_01.usd",
            (-12.4, -2.0),
            90.0,
        ),
        (
            "Goods0",
            f"{ship}/Cardboard_Boxes_on_Pallet/Pallet_Asm_A/Pallet_Asm_A02_91x91x51cm_PR_V_NVD_01.usd",
            (12.3, -9.2),
            20.0,
        ),
        (
            "Goods1",
            f"{ship}/Cardboard_Boxes_on_Pallet/Pallet_Asm_B/Pallet_Asm_B02_111x111x129cm_PR_V_NVD_01.usd",
            (9.6, -9.6),
            100.0,
        ),
        (
            "Goods2",
            f"{ship}/Wood_Crate_on_Pallet/HeavyDuty_A/HeavyDutyWoodCrateAssembly_A01_PR_NVD_01.usd",
            (-6.0, -8.8),
            0.0,
        ),
    ]
    for name, url, (x, y), rz in props:
        kit.ref(f"/World/Dressing/{name}", url, (x, y, 0.0), rz)


def build_environment(h, assets: Path) -> None:
    tex = build_all(assets / "textures")
    build_shell(h, tex)
    build_lighting(h, tex)
    build_walls_dressing(h, tex)
    build_cell_fence(h)
    build_dressing(h)
