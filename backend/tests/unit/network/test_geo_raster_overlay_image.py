"""The pixels of a project raster overlay: what is accepted and where rows land."""

from __future__ import annotations

import io
import math
import uuid

import numpy as np
import pytest
from PIL import Image

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.modules.managed_pipelines.function_geo_overlay import admit_output_overlay
from backend.modules.managed_pipelines.service import ManagedPipelineValidationError
from backend.modules.ontology.geo.raster_overlay_image import (
    RasterOverlayImageError,
    _RenditionCache,
    inspect_overlay_image,
    mercator_rendition,
    mercator_rows,
    rendition_version,
)


def _encoded(image: Image.Image, image_format: str, **options) -> bytes:
    out = io.BytesIO()
    image.save(out, format=image_format, **options)
    return out.getvalue()


def _mercator_y(latitude: float) -> float:
    return math.log(math.tan(math.pi / 4 + math.radians(latitude) / 2))


def test_png_and_webp_are_read_from_their_bytes() -> None:
    png = inspect_overlay_image(_encoded(Image.new("RGBA", (5, 3)), "PNG"))
    assert (png.content_type, png.width, png.height) == ("image/png", 5, 3)
    webp = inspect_overlay_image(_encoded(Image.new("RGB", (2, 7)), "WEBP"))
    assert (webp.content_type, webp.width, webp.height) == ("image/webp", 2, 7)


@pytest.mark.parametrize(
    "data",
    [
        _encoded(Image.new("RGB", (4, 4)), "JPEG"),
        _encoded(Image.new("RGB", (4, 4)), "GIF"),
        b"\x89PNG\r\n\x1a\n" + b"\x00" * 40,
        b"<svg xmlns='http://www.w3.org/2000/svg'/>",
    ],
)
def test_anything_else_is_refused(data: bytes) -> None:
    with pytest.raises(RasterOverlayImageError):
        inspect_overlay_image(data)


def test_an_animation_is_refused() -> None:
    frames = [Image.new("RGBA", (4, 4), (index * 60, 0, 0, 255)) for index in range(3)]
    animated = _encoded(frames[0], "WEBP", save_all=True, append_images=frames[1:])
    with pytest.raises(RasterOverlayImageError, match="still images"):
        inspect_overlay_image(animated)


def test_pixel_caps_are_checked_before_the_image_is_decoded() -> None:
    with pytest.raises(RasterOverlayImageError, match="pixels"):
        inspect_overlay_image(_encoded(Image.new("1", (4097, 4097)), "PNG"))


def test_each_mercator_row_shows_the_latitude_it_sits_at() -> None:
    south, north, height = 30.0, 60.0, 300
    rows = mercator_rows(height, south=south, north=north)
    assert rows[0] == 0 and rows[-1] == height - 1
    assert np.all(np.diff(rows) >= 0)
    top, bottom = _mercator_y(north), _mercator_y(south)
    for output_row in (0, 75, 150, 225, 299):
        centre = top + (output_row + 0.5) * (bottom - top) / height
        latitude = math.degrees(2 * math.atan(math.exp(centre)) - math.pi / 2)
        source_latitude = north - (rows[output_row] + 0.5) * (north - south) / height
        assert abs(source_latitude - latitude) <= (north - south) / height
    # Not a plain copy: Mercator stretches the northern rows, so the map's
    # middle (about 47.1 N here) shows a source row north of the image's
    # middle (45 N). Without the warp the image would sit that far off.
    assert rows[height // 2] == 129


def test_a_campus_sized_image_is_almost_unchanged() -> None:
    rows = mercator_rows(1000, south=37.05, north=37.08)
    assert np.max(np.abs(rows - np.arange(1000))) <= 1


def test_the_rendition_keeps_every_colour_the_legend_names() -> None:
    bands = Image.new("RGBA", (3, 90))
    palette = [(253, 231, 37, 255), (33, 145, 140, 255), (68, 1, 84, 204)]
    for y in range(90):
        for x in range(3):
            bands.putpixel((x, y), palette[y // 30])
    rendered = Image.open(
        io.BytesIO(mercator_rendition(_encoded(bands, "PNG"), south=10.0, north=70.0))
    )
    assert rendered.size == (3, 90)
    assert set(rendered.getdata()) == set(palette)


def test_a_rendition_version_changes_with_the_file_and_the_latitudes() -> None:
    file_id = uuid.uuid4()
    base = rendition_version(file_id, 37.05, 37.08)
    assert rendition_version(file_id, 37.05, 37.08) == base
    assert rendition_version(file_id, 37.05, 37.09) != base
    assert rendition_version(uuid.uuid4(), 37.05, 37.08) != base
    assert "/" not in base and "." not in base


def test_the_rendition_cache_evicts_oldest_past_its_budget() -> None:
    cache = _RenditionCache(budget=10)
    cache.put("a", b"12345")
    cache.put("b", b"12345")
    assert cache.get("a") == b"12345"
    cache.put("c", b"12345")
    assert cache.get("b") is None, "b was least recently used"
    assert cache.get("a") == b"12345" and cache.get("c") == b"12345"
    cache.put("huge", b"x" * 11)
    assert cache.get("huge") is None


def _file_output(**declaration) -> dict:
    return {
        "asset_kind": "file",
        "filename": "noise.png",
        "content_type": "image/png",
        "geo_overlay": {
            "key": "noise",
            "label": "Noise",
            "bounds": [-77.62, 37.05, -77.58, 37.08],
            **declaration,
        },
    }


def test_a_function_output_declares_a_checked_overlay() -> None:
    admitted = admit_output_overlay(_file_output(opacity=0.5), index=0)
    assert admitted is not None
    assert admitted.key == "noise" and admitted.settings.opacity == 0.5
    assert admit_output_overlay({"asset_kind": "file"}, index=0) is None


@pytest.mark.parametrize(
    "output",
    [
        {"asset_kind": "file", "geo_overlay": "noise"},
        _file_output(key="Not A Key"),
        _file_output(bounds=[1, 2, 3]),
        _file_output(unknown_setting=True),
    ],
)
def test_a_bad_declaration_fails_the_output_before_its_file_is_written(output: dict) -> None:
    with pytest.raises(ManagedPipelineValidationError, match=r"outputs\[2\]\.geo_overlay"):
        admit_output_overlay(output, index=2)


def test_a_function_running_in_a_branch_cannot_publish_an_overlay() -> None:
    with selected_branch_scope(uuid.uuid4()):
        with pytest.raises(ManagedPipelineValidationError, match="Main"):
            admit_output_overlay(_file_output(), index=0)


def test_viewers_opening_a_new_overlay_together_render_it_once() -> None:
    import threading
    import time

    from backend.modules.ontology.geo.raster_overlay_image import cached_rendition, rendition_cache

    version = f"single-flight-{uuid.uuid4().hex}"
    renders: list[int] = []

    def render() -> bytes:
        renders.append(1)
        time.sleep(0.05)
        return b"png"

    results: list[bytes] = []
    threads = [
        threading.Thread(target=lambda: results.append(cached_rendition(version, render)))
        for _ in range(6)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert results == [b"png"] * 6
    assert len(renders) == 1
    assert rendition_cache.get(version) == b"png"
