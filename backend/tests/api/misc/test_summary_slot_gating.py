"""The summary slot bounds foreground summarization, not cheap warm reads.

Oct 9 2026: the slot (2 per API process) was taken before ANY history_summary
read, so a public app issuing two concurrent cohort reads served from a packed
projection starved the third visitor with "Time-series summaries are busy".
"""

from datetime import UTC, datetime

import pytest

from backend.api.ontology import entity_batch, entity_cohort, entity_cohort_sources
from backend.modules.ontology.timeseries.summary import HistorySummaryRequest
from backend.modules.ontology.timeseries.summary_index import build_summary_index
from backend.modules.ontology.timeseries.summary_result_cache import (
    CachedCohortIndex,
    SummaryCacheContext,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

URL = "/api/ontology/entities/timeseries-snapshot/batch"


@pytest.fixture
def exhausted_slots():
    held = 0
    while entity_batch._SUMMARY_SLOTS.acquire(blocking=False):
        held += 1
    try:
        yield
    finally:
        for _ in range(held):
            entity_batch._SUMMARY_SLOTS.release()


def _cohort_body(projection: bool):
    summary = {
        "start": "2025-01-01T00:00:00Z",
        "end": "2025-12-31T00:00:00Z",
        "anchor_property": "points",
        "timestamp_mode": "none",
        "include_source_refs": False,
    }
    if projection:
        summary["projection"] = {"measures": ["entity_count"]}
    return {
        "entity_ids": [],
        "cohort": {"entity_type": "player", "view": "summary"},
        "as_of": "2025-12-31T00:00:00Z",
        "include_snapshot": False,
        "property_names": ["points"],
        "history_summary": summary,
    }


def _context():
    return SummaryCacheContext("current-prefix", stable_prefix="shape-prefix", revision="rev")


@pytest.mark.parametrize("fresh", [True, False])
def test_a_projection_read_never_takes_a_slot(
    admin_client, project, monkeypatch, exhausted_slots, fresh
):
    request = HistorySummaryRequest(
        start=datetime(2025, 1, 1, tzinfo=UTC),
        end=datetime(2025, 12, 31, tzinfo=UTC),
        anchor_property="points",
        projection={"measures": ["entity_count"]},
    )
    index = CachedCohortIndex(build_summary_index({}, request), "rev", fresh)
    monkeypatch.setattr(entity_cohort, "summary_cache_context", lambda *a, **k: _context())
    monkeypatch.setattr(entity_cohort, "register_summary_shape", lambda *a, **k: None)
    monkeypatch.setattr(entity_cohort, "read_cached_cohort_projection", lambda *a, **k: None)
    monkeypatch.setattr(entity_cohort, "read_cached_cohort_index", lambda *a, **k: index)
    monkeypatch.setattr(
        entity_cohort_sources,
        "discover_cached_cohort_sources",
        lambda *a, **k: pytest.fail("a warm projection must not discover sources"),
    )

    response = admin_client.post(
        URL, params={"project_id": str(project.id)}, json=_cohort_body(projection=True)
    )

    assert response.status_code == 200, response.text


def test_a_packed_cohort_read_never_takes_a_slot(
    admin_client, project, monkeypatch, exhausted_slots
):
    monkeypatch.setattr(entity_cohort, "summary_cache_context", lambda *a, **k: _context())
    monkeypatch.setattr(entity_cohort, "register_summary_shape", lambda *a, **k: None)
    monkeypatch.setattr(entity_cohort, "read_cached_cohort_index", lambda *a, **k: None)
    monkeypatch.setattr(
        entity_cohort,
        "read_cached_cohort_projection",
        lambda *a, **k: entity_cohort.CachedCohortProjection({}, "rev", True),
    )
    monkeypatch.setattr(
        entity_cohort_sources,
        "discover_cached_cohort_sources",
        lambda *a, **k: pytest.fail("a fresh packed cohort must not discover sources"),
    )
    monkeypatch.setattr(
        entity_cohort,
        "summarize_cached_cohort",
        lambda *a, **k: pytest.fail("a fresh packed cohort must not summarize"),
    )

    response = admin_client.post(
        URL, params={"project_id": str(project.id)}, json=_cohort_body(projection=False)
    )

    assert response.status_code == 200, response.text


def test_foreground_discovery_is_still_bounded_by_the_slots(
    admin_client, project, monkeypatch, exhausted_slots
):
    monkeypatch.setattr(entity_cohort, "summary_cache_context", lambda *a, **k: _context())
    monkeypatch.setattr(entity_cohort, "register_summary_shape", lambda *a, **k: None)
    monkeypatch.setattr(entity_cohort, "read_cached_cohort_projection", lambda *a, **k: None)
    monkeypatch.setattr(entity_cohort, "read_cached_cohort_index", lambda *a, **k: None)
    monkeypatch.setattr(entity_cohort_sources, "read_cached_cohort_sources", lambda *a, **k: None)
    monkeypatch.setattr(
        entity_cohort_sources,
        "discover_cached_cohort_sources",
        lambda *a, **k: pytest.fail("discovery must not start without a slot"),
    )

    response = admin_client.post(
        URL, params={"project_id": str(project.id)}, json=_cohort_body(projection=False)
    )

    assert response.status_code == 503
    assert response.headers["Retry-After"] == "1"
    assert "busy" in response.json()["detail"]


def test_a_slot_is_taken_once_and_released_after_expensive_work(admin_client, project, monkeypatch):
    taken: list[int] = []
    real = entity_batch._SUMMARY_SLOTS
    monkeypatch.setattr(entity_cohort, "summary_cache_context", lambda *a, **k: _context())
    monkeypatch.setattr(entity_cohort, "register_summary_shape", lambda *a, **k: None)
    monkeypatch.setattr(entity_cohort, "read_cached_cohort_projection", lambda *a, **k: None)
    monkeypatch.setattr(entity_cohort, "read_cached_cohort_index", lambda *a, **k: None)
    monkeypatch.setattr(entity_cohort_sources, "read_cached_cohort_sources", lambda *a, **k: None)
    monkeypatch.setattr(
        entity_cohort_sources,
        "discover_cached_cohort_sources",
        lambda *a, **k: taken.append(real._value) or [],
    )

    response = admin_client.post(
        URL, params={"project_id": str(project.id)}, json=_cohort_body(projection=False)
    )

    assert response.status_code == 200, response.text
    assert taken == [1]  # one of the two permits was held during discovery
    assert real._value == 2  # and released afterwards
