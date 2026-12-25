"""Render every Lodge logo file that carries the name from one source.

Usage (from the repo root):

    uv run --no-project --with fonttools==4.69.1 --with brotli==1.2.1 \
        --with uharfbuzz==0.57.0 \
        python scripts/brand/render_brand.py

Writes the horizontal, wordmark and stacked lockups, the app icons that are
large enough to read the word (180 px and up), and the social avatar. Browser
tab favicons (16 and 32 px) keep the bare mark because the word is a blur at
that size. PNGs are rasterised with `rsvg-convert` (Homebrew `librsvg`).
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from lockup import (  # noqa: E402
    MARK_BOX,
    PlacedWord,
    Word,
    mark_group,
    outline_word,
    stacked_body,
    svg_document,
)

ROOT = Path(__file__).resolve().parents[2]
INK = "#0d111b"
INK_ON_DARK = "#ecf2fe"
ICON_INK = "#ffffff"
SLATE = "#020617"
BLACK = "#000000"

# The horizontal lockup keeps the canvas and mark placement the site headers
# were laid out against, so swapping the file does not move any header.
HORIZONTAL_MARK_SCALE = 0.5234375
HORIZONTAL_MARK_ORIGIN = (56.0, 66.0)
HORIZONTAL_WORD_LEFT = 365.0
HORIZONTAL_BASELINE = 258.0
HORIZONTAL_CAP = 128.0
TIGHT_VIEW_BOX = "80 50 900 300"
WORDMARK_LEFT = 48.0
WORDMARK_BASELINE = 218.0
WORDMARK_CAP = 150.0
# Link-preview badge: the white horizontal lockup on a dark plate, sized for a
# 1200 x 630 card. landing/tools/render_og_cards.py stamps it into the corner.
OG_BADGE_PATH = "landing/branding/lodge-og-badge.png"
OG_BADGE_MARK = 44.0
OG_BADGE_PAD = 18.0


# The header mark, in canvas pixels: top-left of its ink and its height.
HEADER_MARK_HEIGHT = (MARK_BOX[3] - MARK_BOX[1]) * HORIZONTAL_MARK_SCALE
HEADER_MARK_X = HORIZONTAL_MARK_ORIGIN[0] + MARK_BOX[0] * HORIZONTAL_MARK_SCALE
HEADER_MARK_Y = HORIZONTAL_MARK_ORIGIN[1] + MARK_BOX[1] * HORIZONTAL_MARK_SCALE

LANDING_BRANDING = "landing/branding"
FRONTEND_BRANDING = "frontend/public/branding"
# Each layout ships as a plain file, a "-dark" file (dark ink, for light
# surfaces) and a "-white" file. Plain and "-white" also ship as PNGs.
VARIANTS = {"": INK, "-dark": INK, "-white": INK_ON_DARK}
PNG_VARIANTS = ("", "-white")
# The tight header lockup ships in dark ink only.
TIGHT_NAME = "lodge-horizontal-tight-dark"
# Copies served from the docs site, keyed by the landing file they mirror.
# The docs navbar logo has always been the tight horizontal lockup.
DOCS_COPIES = {
    "lodge-horizontal": "docs-site/static/img/lodge-horizontal.svg",
    "lodge-horizontal-dark": "docs-site/static/img/lodge-horizontal-dark.svg",
    TIGHT_NAME: "docs-site/static/img/lodge-wordmark.svg",
}

# App icons get the stacked lockup in white on each site's own background.
ICON_SIZES = {
    "apple-touch-icon.png": 180,
    "android-chrome-192x192.png": 192,
    "android-chrome-512x512.png": 512,
}
ICON_DIRS = {
    "landing/favicon": SLATE,
    "docs-site/static/img": SLATE,
    "frontend/public/favicon": BLACK,
}
# Single files outside those folders: (path, size, background).
EXTRA_ICONS = (
    ("frontend/public/apple-touch-icon.png", 180, BLACK),
    # Profile picture for LinkedIn, X, YouTube, GitHub and the directories.
    # Every one of them crops to a circle, which the stacked block clears.
    ("landing/branding/lodge-avatar.png", 1024, SLATE),
)


def horizontal_body(word: Word, color: str) -> str:
    placed = PlacedWord(word, HORIZONTAL_CAP)
    return mark_group(color, HEADER_MARK_X, HEADER_MARK_Y, HEADER_MARK_HEIGHT) + placed.group(
        color, HORIZONTAL_WORD_LEFT, HORIZONTAL_BASELINE
    )


def layout_svgs(word: Word) -> dict[str, str]:
    """File stem -> SVG for every lockup file under landing/branding."""
    svgs = {TIGHT_NAME: svg_document(900, 300, horizontal_body(word, INK), TIGHT_VIEW_BOX)}
    for suffix, color in VARIANTS.items():
        svgs[f"lodge-horizontal{suffix}"] = svg_document(1200, 400, horizontal_body(word, color))
        wordmark = PlacedWord(word, WORDMARK_CAP).group(color, WORDMARK_LEFT, WORDMARK_BASELINE)
        svgs[f"lodge-wordmark{suffix}"] = svg_document(1000, 300, wordmark)
        svgs[f"lodge-stacked{suffix}"] = svg_document(1600, 1600, stacked_body(word, color, 1600))
    return svgs


def png_stems() -> list[str]:
    return [
        f"lodge-{layout}{suffix}"
        for layout in ("horizontal", "wordmark", "stacked")
        for suffix in PNG_VARIANTS
    ]


def app_icons() -> dict[tuple[int, str], list[str]]:
    """(size, background) -> every path that gets that exact icon."""
    icons: dict[tuple[int, str], list[str]] = {}
    for folder, background in ICON_DIRS.items():
        for name, size in ICON_SIZES.items():
            icons.setdefault((size, background), []).append(f"{folder}/{name}")
    for path, size, background in EXTRA_ICONS:
        icons.setdefault((size, background), []).append(path)
    return icons


def og_badge_svg(word: Word) -> tuple[str, int]:
    """Badge SVG and its width.

    Same proportions as the horizontal lockup, so it reads as the header logo.
    """
    ratio = OG_BADGE_MARK / HEADER_MARK_HEIGHT
    placed = PlacedWord(word, HORIZONTAL_CAP * ratio)
    word_left = OG_BADGE_PAD + (HORIZONTAL_WORD_LEFT - HEADER_MARK_X) * ratio
    baseline = OG_BADGE_PAD + (HORIZONTAL_BASELINE - HEADER_MARK_Y) * ratio
    width = round(word_left + placed.width + OG_BADGE_PAD * 1.3)
    height = round(OG_BADGE_MARK + OG_BADGE_PAD * 2)
    body = (
        f'<rect width="{width}" height="{height}" rx="{height * 0.22:.1f}" '
        f'fill="{SLATE}" fill-opacity="0.88"/>'
        + mark_group(ICON_INK, OG_BADGE_PAD, OG_BADGE_PAD, OG_BADGE_MARK)
        + placed.group(ICON_INK, word_left, baseline)
    )
    return svg_document(width, height, body), width


def app_icon_svg(word: Word, background: str) -> str:
    body = f'<rect width="512" height="512" fill="{background}"/>' + stacked_body(
        word, ICON_INK, 512
    )
    return svg_document(512, 512, body)


def rasterise(svg_path: Path, png_path: Path, width: int) -> None:
    png_path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            "rsvg-convert",
            "--width",
            str(width),
            "--keep-aspect-ratio",
            str(svg_path),
            "-o",
            str(png_path),
        ],
        check=True,
    )


def png_width(path: Path) -> int:
    """Width of an existing PNG, read from its IHDR chunk, so re-renders keep their size."""
    header = path.read_bytes()[:24]
    if header[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError(f"{path} is not a PNG")
    return int.from_bytes(header[16:20], "big")


def main() -> None:
    if shutil.which("rsvg-convert") is None:
        raise SystemExit("rsvg-convert is required (brew install librsvg)")
    word = outline_word()
    written: list[Path] = []

    def copy(source: Path, target: str) -> None:
        shutil.copyfile(source, ROOT / target)
        written.append(ROOT / target)

    for stem, svg in layout_svgs(word).items():
        svg_path = ROOT / LANDING_BRANDING / f"{stem}.svg"
        svg_path.write_text(svg)
        written.append(svg_path)
        if stem != TIGHT_NAME:
            copy(svg_path, f"{FRONTEND_BRANDING}/{stem}.svg")
        if stem in DOCS_COPIES:
            copy(svg_path, DOCS_COPIES[stem])
    for stem in png_stems():
        png_path = ROOT / LANDING_BRANDING / f"{stem}.png"
        rasterise(ROOT / LANDING_BRANDING / f"{stem}.svg", png_path, png_width(png_path))
        written.append(png_path)
        copy(png_path, f"{FRONTEND_BRANDING}/{stem}.png")
    with tempfile.TemporaryDirectory() as scratch:
        for (size, background), paths in app_icons().items():
            svg_path = Path(scratch) / f"icon-{background.lstrip('#')}.svg"
            svg_path.write_text(app_icon_svg(word, background))
            first = ROOT / paths[0]
            rasterise(svg_path, first, size)
            written.append(first)
            for path in paths[1:]:
                copy(first, path)
        badge_svg = Path(scratch) / "og-badge.svg"
        badge, badge_width = og_badge_svg(word)
        badge_svg.write_text(badge)
        # Rendered at 2x so the stamp stays crisp on cards shown at retina size.
        rasterise(badge_svg, ROOT / OG_BADGE_PATH, badge_width * 2)
        written.append(ROOT / OG_BADGE_PATH)
    for path in written:
        print(path.relative_to(ROOT))


if __name__ == "__main__":
    main()
