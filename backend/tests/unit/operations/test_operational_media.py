from __future__ import annotations

import pytest
from fastapi import HTTPException

from backend.modules.operational_media import parse_operational_media_metadata


def test_parses_complete_before_image_context() -> None:
    metadata = parse_operational_media_metadata(
        caption="  Gate opened  ",
        captured_at=None,
        source_label=" Camera 4 ",
        source_class="observed",
        role="before",
        collection_id=" gate-change ",
        latitude=41.88,
        longitude=-87.63,
        footprint_json="[[-87.64,41.87],[-87.62,41.87],[-87.63,41.89]]",
    )

    assert metadata is not None
    assert metadata.caption == "Gate opened"
    assert metadata.collection_id == "gate-change"
    assert metadata.footprint == [(-87.64, 41.87), (-87.62, 41.87), (-87.63, 41.89)]


def test_comparison_image_requires_collection() -> None:
    with pytest.raises(HTTPException) as exc_info:
        parse_operational_media_metadata(
            caption=None,
            captured_at=None,
            source_label=None,
            source_class="observed",
            role="after",
            collection_id=None,
            latitude=None,
            longitude=None,
            footprint_json=None,
        )

    assert exc_info.value.status_code == 422


def test_rejects_partial_location() -> None:
    with pytest.raises(HTTPException) as exc_info:
        parse_operational_media_metadata(
            caption="Observation",
            captured_at=None,
            source_label=None,
            source_class=None,
            role=None,
            collection_id=None,
            latitude=41.88,
            longitude=None,
            footprint_json=None,
        )

    assert exc_info.value.status_code == 422
