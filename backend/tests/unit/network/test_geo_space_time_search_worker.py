from __future__ import annotations

import uuid

from backend.models.knowledge.geo_space_time_searches import GeoSpaceTimeSearchRun


def test_search_run_defaults_preserve_complete_empty_result() -> None:
    run = GeoSpaceTimeSearchRun(
        tenant_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        request={
            "polygon": {"type": "Polygon", "coordinates": []},
            "start": "2026-08-12T00:00:00+00:00",
            "end": "2026-08-12T01:00:00+00:00",
            "granularity": "raw",
        },
    )

    assert run.status == "queued"
    assert run.candidate_entity_ids == []
    assert run.results == []
    assert run.cancel_requested_at is None
