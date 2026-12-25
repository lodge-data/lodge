"""Shared dimensions: one definition for the Blender generators and the Isaac scene.

Pure Python, meters, Z up. Imported by `blender/*.py` (inside Blender's interpreter) and by
`scene/*.py`, so a rack the generator builds and the slot the scene fills cannot drift apart.
"""

from __future__ import annotations

# --- machine envelopes (local frame: origin = floor centre, front faces -Y) ---------------------
VMC_DEPTH = 2.10  # front plane at local y = -VMC_DEPTH / 2
VMC_WIDTH = 2.30
VMC_TABLE_Y = -0.55  # spindle and table axis, local y: 0.5 m behind the door plane
VMC_TABLE_Z = 0.92  # top of the work-holding fixture, local z
LATHE_WIDTH, LATHE_DEPTH, LATHE_HEIGHT = 3.10, 1.90, 1.95
CMM_TABLE_Z = 0.95  # granite working surface
SAW_VISE_Z = 0.96

PEDESTAL_HEIGHT = 1.0  # cobot mount height: puts the shoulder level with the work at the table

# --- door travel (m) -----------------------------------------------------------------------------
VMC_DOOR_TRAVEL = 0.56
LATHE_DOOR_TRAVEL = 0.70

# --- parts (m) -----------------------------------------------------------------------------------
PART_SIZE = {
    "manifold": (0.120, 0.090, 0.060),
    "bracket": (0.100, 0.060, 0.050),
    "shaft": (0.180, 0.032, 0.032),
    "valve_body": (0.100, 0.080, 0.075),
}

# --- tote racks: a tote is a shallow tray, parts stand in a grid inside it -----------------------
TOTE_SIZE = (0.66, 0.44, 0.12)
TOTE_GRID = (4, 3)  # parts along x, along y
RACK_RAW_LEVELS = (0.40, 1.00, 1.60)  # tote floor heights
RACK_RAW_SIZE = (2.20, 0.80, 1.90)
RACK_SMALL_LEVELS = (0.55, 1.05)
RACK_SMALL_SIZE = (1.50, 0.70, 1.45)
CART_SIZE = (1.10, 0.70, 0.95)  # utility cart, one tote on each of two shelves
CART_SHELVES = (0.30, 0.78)


def tote_part_offsets(grid: tuple[int, int] = TOTE_GRID) -> list[tuple[float, float]]:
    """Part positions inside a tote, relative to the tote centre."""
    nx, ny = grid
    sx, sy = (TOTE_SIZE[0] - 0.12) / nx, (TOTE_SIZE[1] - 0.12) / ny
    return [
        ((i + 0.5) * sx - (TOTE_SIZE[0] - 0.12) / 2, (j + 0.5) * sy - (TOTE_SIZE[1] - 0.12) / 2)
        for j in range(ny)
        for i in range(nx)
    ]


def rack_tote_centres(
    size: tuple[float, float, float], levels: tuple[float, ...], totes_per_level: int
) -> list[tuple[float, float, float]]:
    """Tote floor centres inside a rack whose origin is its floor centre."""
    gap = size[0] / totes_per_level
    return [
        (-size[0] / 2 + gap * (k + 0.5), 0.0, z + 0.02)
        for z in levels
        for k in range(totes_per_level)
    ]
