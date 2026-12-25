"""History compaction follows the selected model's context window."""

from __future__ import annotations

import pytest

from backend.core.agent.compact import (
    COMPACT_THRESHOLD_RATIO,
    compact_threshold,
)

pytestmark = pytest.mark.unit


def test_threshold_scales_with_model_context_window() -> None:
    assert compact_threshold(1_000_000) == 900_000
    assert compact_threshold(272_000) == 244_800
    assert compact_threshold(128_000) == 115_200


def test_threshold_always_leaves_output_headroom() -> None:
    small = 20_000
    assert compact_threshold(small) == int(small * COMPACT_THRESHOLD_RATIO)
    assert compact_threshold(small) < small
