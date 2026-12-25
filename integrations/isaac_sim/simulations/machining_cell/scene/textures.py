"""Procedural textures for the shop shell: worn concrete, wall panels, oil stains, signs.

Written once to <assets>/textures as PNG. numpy and Pillow only, deterministic, no downloads.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

FONT_BOLD = (
    "LiberationSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "DejaVuSans-Bold.ttf",
)


def _fbm(rng: np.random.Generator, size: int, beta: float = 2.2) -> np.ndarray:
    """Tileable 1/f noise in [0, 1]: white noise shaped in the frequency domain, so the left edge
    meets the right edge and the texture repeats without seams."""
    spectrum = np.fft.fft2(rng.standard_normal((size, size)))
    fx = np.fft.fftfreq(size)[:, None]
    fy = np.fft.fftfreq(size)[None, :]
    radius = np.sqrt(fx**2 + fy**2)
    radius[0, 0] = 1.0
    field = np.fft.ifft2(spectrum / radius**beta).real.astype(np.float32)
    field -= field.min()
    return field / max(float(field.max()), 1e-6)


def concrete(path: Path, size: int = 1024, seed: int = 3) -> None:
    rng = np.random.default_rng(seed)
    base = 0.36 + 0.14 * (_fbm(rng, size) - 0.5)
    grain = rng.normal(0.0, 0.018, (size, size)).astype(np.float32)
    pits = (_fbm(rng, size, 0.6) > 0.80).astype(np.float32) * 0.045
    # saw-cut control joints every half tile, darker and thin
    joint = np.zeros((size, size), np.float32)
    joint[size // 2 - 1 : size // 2 + 1, :] = 0.06
    joint[:, size // 2 - 1 : size // 2 + 1] = 0.06
    lum = np.clip(base + grain - pits - joint, 0.05, 0.9)
    rgb = np.stack([lum * 1.0, lum * 1.0, lum * 0.97], -1)
    Image.fromarray((rgb * 255).astype(np.uint8)).save(path)


def wall_panel(path: Path, size: int = 1024, seed: int = 5) -> None:
    """Painted corrugated steel: vertical ribs with a dirt gradient toward the floor."""
    rng = np.random.default_rng(seed)
    x = np.arange(size, dtype=np.float32)
    rib = 0.5 + 0.5 * np.sin(x / size * 2 * np.pi * 16)
    lum = 0.64 + 0.08 * (rib[None, :] - 0.5) + 0.05 * (_fbm(rng, size, 1.6) - 0.5)
    lum = lum + rng.normal(0.0, 0.006, (size, size))
    rgb = np.stack([lum * 0.96, lum * 0.98, lum], -1)
    Image.fromarray((np.clip(rgb, 0, 1) * 255).astype(np.uint8)).save(path)


def epoxy_zone(
    path: Path,
    x0: float,
    x1: float,
    y0: float,
    y1: float,
    stains: list[tuple[float, float, float, float]],
    seed: int = 12,
    px_per_m: int = 150,
) -> None:
    """The painted floor of the cell: epoxy blue-grey with mottling, oil stains where machines and
    carts drip (world x, y, radius, squash) and scuffs along the aisle. One texture for the zone."""
    from PIL import ImageFilter

    rng = np.random.default_rng(seed)
    w, h = int((x1 - x0) * px_per_m), int((y1 - y0) * px_per_m)
    mottle = (
        np.asarray(
            Image.fromarray((_fbm(rng, 512, 1.8) * 255).astype(np.uint8)).resize(
                (w, h), Image.BICUBIC
            ),
            dtype=np.float32,
        )
        / 255.0
    )
    base = np.array([0.20, 0.25, 0.30], np.float32)
    img = base[None, None, :] * (0.88 + 0.22 * mottle[..., None])
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    shade = np.ones((h, w), np.float32)
    for sx, sy, r, squash in stains:
        px, py = (sx - x0) * px_per_m, (y1 - sy) * px_per_m
        d = np.hypot((xx - px) / (r * px_per_m), (yy - py) / (r * px_per_m * squash))
        shade *= 1.0 - 0.62 * np.exp(-(d**2) * 2.2)
    scuff = Image.new("L", (w, h), 0)
    draw = ImageDraw.Draw(scuff)
    for _ in range(26):
        yline = rng.uniform(0.0, h)
        x_start = rng.uniform(0, w * 0.6)
        draw.line(
            [
                (x_start, yline),
                (x_start + rng.uniform(w * 0.1, w * 0.4), yline + rng.uniform(-30, 30)),
            ],
            fill=255,
            width=int(rng.integers(2, 7)),
        )
    scuff = np.asarray(scuff.filter(ImageFilter.GaussianBlur(3)), dtype=np.float32) / 255.0
    img = img * shade[..., None] + 0.06 * scuff[..., None]
    Image.fromarray((np.clip(img, 0, 1) * 255).astype(np.uint8)).save(path)


def _font(px: int):
    for name in FONT_BOLD:
        try:
            return ImageFont.truetype(name, px)
        except OSError:
            continue
    return ImageFont.load_default(size=px)


def sign(path: Path, lines: list[str], bg: tuple, fg: tuple, size=(512, 256)) -> None:
    img = Image.new("RGB", size, bg)
    d = ImageDraw.Draw(img)
    d.rectangle((6, 6, size[0] - 7, size[1] - 7), outline=fg, width=6)
    h = size[1] // (len(lines) + 1)
    for i, text in enumerate(lines):
        px = int(h * 0.7)
        font = _font(px)
        while d.textlength(text, font=font) > size[0] - 40 and px > 10:
            px -= 4
            font = _font(px)
        w = d.textlength(text, font=font)
        d.text(((size[0] - w) / 2, h * (i + 0.65) - h * 0.35), text, font=font, fill=fg)
    img.save(path)


SIGNS = {
    "sign_ppe": (["EYE AND EAR", "PROTECTION"], (0.0, 0.32, 0.6), (255, 255, 255)),
    "sign_aisle": (["WALKWAY", "KEEP CLEAR"], (240, 200, 20), (20, 20, 20)),
    "sign_cell": (["CNC CELL 1", "AUTHORISED ONLY"], (20, 24, 28), (235, 235, 230)),
    "sign_exit": (["EXIT"], (0, 120, 60), (255, 255, 255)),
    "sign_firstaid": (["FIRST AID"], (0, 130, 70), (255, 255, 255)),
    "sign_quality": (["INSPECTION", "HOLD AREA"], (200, 40, 30), (255, 255, 255)),
}


def build_all(out: Path) -> dict[str, Path]:
    out.mkdir(parents=True, exist_ok=True)
    paths = {"concrete": out / "concrete.png", "wall": out / "wall_panel.png"}
    if not all(p.exists() for p in paths.values()):
        concrete(paths["concrete"])
        wall_panel(paths["wall"])
    for name, (lines, bg, fg) in SIGNS.items():
        target = out / f"{name}.png"
        if not target.exists():
            bgc = tuple(int(c * 255) if isinstance(c, float) else c for c in bg)
            sign(target, lines, bgc, fg)
        paths[name] = target
    return paths
