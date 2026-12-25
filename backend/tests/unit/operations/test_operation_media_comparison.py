"""Deterministic evidence output for governed image comparison."""

from __future__ import annotations

from io import BytesIO

import pytest
from PIL import Image, ImageDraw

from backend.modules.ontology.operations.media_comparison import compare_images

pytestmark = pytest.mark.unit


def _image(*, changed: bool) -> bytes:
    image = Image.new("RGB", (100, 80), "white")
    if changed:
        ImageDraw.Draw(image).rectangle((60, 20, 79, 39), fill="red")
    output = BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


def test_comparison_returns_explicit_no_change() -> None:
    original = _image(changed=False)
    result = compare_images(original, original)

    assert result["change_detected"] is False
    assert result["changed_pixel_ratio"] == 0
    assert result["evidence_regions"] == []
    assert result["confidence"] == 1.0


def test_comparison_localizes_changed_pixels() -> None:
    result = compare_images(_image(changed=False), _image(changed=True))

    assert result["change_detected"] is True
    assert result["changed_pixel_ratio"] == 0.05
    assert result["evidence_regions"] == [
        {
            "bbox_normalized": [0.6, 0.25, 0.8, 0.5],
            "changed_pixel_ratio": 0.05,
        }
    ]
