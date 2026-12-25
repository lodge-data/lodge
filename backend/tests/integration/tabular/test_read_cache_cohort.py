"""Stored responses for the time-series cohort summary read."""

from __future__ import annotations

import threading
import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.api.ontology import (
    entity_batch,
    entity_cohort,
    entity_cohort_sources,
    entity_read_recorder,
)
from backend.config import settings
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.modules.ontology.read_cache.identity import gzip_etag
from backend.modules.ontology.timeseries import summary_sources
from backend.modules.ontology.timeseries.cohort import CohortSource
from backend.modules.ontology.timeseries.summary import HistorySummaryRequest
from backend.modules.ontology.timeseries.summary_index import build_summary_index
from backend.modules.ontology.timeseries.summary_result_cache import (
    CachedCohortIndex,
    CachedCohortProjection,
)
from backend.tests.integration.tabular.test_read_cache_page import _seed
from backend.tests.support.read_cache import commit_boundary

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

URL = "/api/ontology/entities/timeseries-snapshot/batch"
SUMMARY = {
    "start": "2025-01-01T00:00:00Z",
    "end": "2025-12-31T00:00:00Z",
    "anchor_property": "points",
    "timestamp_mode": "none",
    "include_source_refs": False,
    "value_fields": ["numeric_count", "sum", "last"],
}
BODY: dict[str, Any] = {
    "entity_ids": [],
    "cohort": {"entity_type": "player", "fields": ["position"], "view": "full"},
    "as_of": "2025-12-31T00:00:00Z",
    "include_snapshot": False,
    "property_names": ["points"],
    "history_summary": SUMMARY,
}


def _packed(person_id: uuid.UUID) -> dict[uuid.UUID, list[dict[str, Any]]]:
    return {
        person_id: [
            {
                "group": {},
                "observation_count": 2,
                "timestamps": [],
                "values": {
                    "points": {"count": 2, "numeric_count": 2, "sum": 30, "last": 20, "first": 10}
                },
            }
        ]
    }


class Harness:
    """A cohort whose summaries are packed and whose summary revision the test controls."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, person: Entity) -> None:
        #: The summary-sources fence the probe reports; ``None`` is "nothing fences it".
        self.revision: str | None = "revision-1"
        self.fresh = True
        self.reads = 0
        self.disclosures: list[tuple[Any, ...]] = []
        source = CohortSource(uuid.uuid4(), person.id, person.id)
        monkeypatch.setattr(
            summary_sources,
            "sources_fence",
            lambda *_a: f"summary:{self.revision}" if self.revision is not None else None,
        )
        monkeypatch.setattr(
            entity_cohort_sources, "discover_cached_cohort_sources", lambda *a, **k: [source]
        )
        monkeypatch.setattr(
            entity_cohort,
            "read_cached_cohort_summaries",
            lambda *a, **k: _packed(person.id) if self.fresh else None,
        )
        monkeypatch.setattr(
            entity_cohort,
            "read_cached_cohort_projection",
            lambda *a, **k: CachedCohortProjection(
                _packed(person.id), self.revision if self.fresh else "old-revision", self.fresh
            ),
        )
        monkeypatch.setattr(
            entity_cohort,
            "summarize_cached_cohort",
            lambda *a, **k: pytest.fail("a packed cohort must not be summarized again"),
        )
        original = entity_batch.read_timeseries_summary_cohort

        def counted(*args: Any, **kwargs: Any):
            self.reads += 1
            return original(*args, **kwargs)

        monkeypatch.setattr(entity_batch, "read_timeseries_summary_cohort", counted)

        def record(session, request, project_id, user, asset_type, asset_id, details):
            self.disclosures.append((str(project_id), asset_type, str(asset_id), details))

        monkeypatch.setattr(entity_read_recorder, "record_entity_content_disclosure", record)


@pytest.fixture
def cohort(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> tuple[Harness, Entity]:
    person = _seed(db_session, project)["Ada"]
    return Harness(monkeypatch, person), person


def _post(client: TestClient, project: Project, body: dict[str, Any] | None = None, **headers):
    return client.post(
        URL, params={"project_id": str(project.id)}, json=body or BODY, headers=headers
    )


def test_a_repeated_cohort_read_is_served_from_stored_bytes(
    admin_client: TestClient, project: Project, cohort: tuple[Harness, Entity]
) -> None:
    harness, _ = cohort

    first = _post(admin_client, project)
    second = _post(admin_client, project)

    assert first.status_code == second.status_code == 200
    assert harness.reads == 1
    assert second.content == first.content
    assert second.headers["etag"] == gzip_etag(first.headers["etag"])
    assert first.json()["summaries_complete"] is True


def test_the_post_read_answers_a_matching_validator_with_a_304(
    admin_client: TestClient, project: Project, cohort: tuple[Harness, Entity]
) -> None:
    harness, _ = cohort
    first = _post(admin_client, project)

    again = _post(admin_client, project, **{"If-None-Match": first.headers["etag"]})
    other = _post(admin_client, project, **{"If-None-Match": '"not-the-validator"'})

    assert again.status_code == 304
    assert again.content == b""
    assert again.headers["etag"] == first.headers["etag"]
    assert other.status_code == 200
    assert other.content == first.content
    assert harness.reads == 1


def test_a_new_summary_revision_makes_the_stored_bytes_unservable(
    admin_client: TestClient, project: Project, cohort: tuple[Harness, Entity]
) -> None:
    harness, _ = cohort
    first = _post(admin_client, project)

    harness.revision = "revision-2"
    second = _post(admin_client, project)

    assert harness.reads == 2
    assert second.headers["etag"] != first.headers["etag"]


def test_an_entity_write_makes_the_stored_bytes_unservable(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    cohort: tuple[Harness, Entity],
) -> None:
    harness, person = cohort
    _post(admin_client, project)

    person.canonical_name = "Ada Renamed"
    db_session.add(person)
    db_session.commit()
    commit_boundary(db_session)
    after = _post(admin_client, project)

    assert harness.reads == 2
    assert after.json()["items"][0]["entity"]["canonical_name"] == "Ada Renamed"


def test_a_response_built_from_a_stale_projection_is_never_stored(
    admin_client: TestClient, project: Project, cohort: tuple[Harness, Entity]
) -> None:
    harness, _ = cohort
    harness.fresh = False

    first = _post(admin_client, project)
    second = _post(admin_client, project)

    assert first.json()["summary_projection"]["status"] == "stale"
    assert "etag" not in first.headers and "etag" not in second.headers
    assert harness.reads == 2


def test_without_a_summary_revision_nothing_is_stored(
    admin_client: TestClient,
    project: Project,
    cohort: tuple[Harness, Entity],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    harness, _ = cohort
    harness.revision = None

    first = _post(admin_client, project)
    second = _post(admin_client, project)

    assert "etag" not in first.headers and "etag" not in second.headers
    assert harness.reads == 2


def test_a_stored_cohort_read_needs_no_recomputation_slot(
    admin_client: TestClient,
    project: Project,
    cohort: tuple[Harness, Entity],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    harness, _ = cohort
    stored = _post(admin_client, project)
    exhausted = threading.BoundedSemaphore(1)
    exhausted.acquire()
    monkeypatch.setattr(entity_batch, "_SUMMARY_SLOTS", exhausted)
    monkeypatch.setattr(entity_batch, "_SUMMARY_SLOT_WAIT_SECONDS", 0.0)

    hit = _post(admin_client, project)
    monkeypatch.setattr(entity_cohort, "read_cached_cohort_projection", lambda *a, **k: None)
    other = _post(
        admin_client,
        project,
        {**BODY, "cohort": {**BODY["cohort"], "limit": 5}},
    )

    assert hit.status_code == 200 and hit.content == stored.content
    assert other.status_code == 503
    # The stored read never entered the handler's computation; the other one did and
    # was refused when it asked for a slot.
    assert harness.reads == 2


def test_a_hit_records_the_disclosure_a_computed_read_records(
    admin_client: TestClient, project: Project, cohort: tuple[Harness, Entity]
) -> None:
    harness, _ = cohort
    _post(admin_client, project)
    computed, harness.disclosures[:] = list(harness.disclosures), []

    _post(admin_client, project)

    assert computed == [(str(project.id), "ontology_entities", str(project.id), computed[0][3])]
    assert computed[0][3] == {"entity_count": 1, "cohort": True}
    assert harness.disclosures == computed


def test_request_order_of_filters_and_group_values_is_not_part_of_the_request(
    admin_client: TestClient, project: Project, cohort: tuple[Harness, Entity]
) -> None:
    harness, _ = cohort
    grouped = {**SUMMARY, "group_by": ["season"]}
    first_body = {
        **BODY,
        "history_summary": grouped,
        "property_names": ["points", "season"],
        "cohort": {
            **BODY["cohort"],
            "prop": ["position:eq:G", "rating:gt:0.1"],
            "group_filters": {"season": ["2024", "2023"]},
        },
    }
    second_body = {
        **BODY,
        "history_summary": grouped,
        "property_names": ["points", "season"],
        "cohort": {
            **BODY["cohort"],
            "prop": ["rating:gt:0.1", "position:eq:G"],
            "group_filters": {"season": ["2023", "2024"]},
        },
    }

    first = _post(admin_client, project, first_body)
    second = _post(admin_client, project, second_body)

    assert first.content == second.content
    assert harness.reads == 1


def test_a_projection_read_is_stored_and_records_its_own_disclosure(
    admin_client: TestClient,
    project: Project,
    cohort: tuple[Harness, Entity],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    harness, person = cohort
    request = HistorySummaryRequest(
        start=datetime(2025, 1, 1, tzinfo=UTC),
        end=datetime(2025, 12, 31, tzinfo=UTC),
        anchor_property="points",
        projection={"measures": ["entity_count", "observation_count"]},
    )
    index = CachedCohortIndex(build_summary_index(_packed(person.id), request), "revision-1", True)
    monkeypatch.setattr(entity_cohort, "register_summary_shape", lambda *a, **k: None)
    monkeypatch.setattr(entity_cohort, "read_cached_cohort_index", lambda *a, **k: index)
    body = {
        **BODY,
        "cohort": {"entity_type": "player", "view": "summary"},
        "history_summary": {
            "start": "2025-01-01T00:00:00Z",
            "end": "2025-12-31T00:00:00Z",
            "anchor_property": "points",
            "projection": {"measures": ["entity_count", "observation_count"]},
        },
    }
    first = _post(admin_client, project, body)
    computed, harness.disclosures[:] = list(harness.disclosures), []
    second = _post(admin_client, project, body)

    assert first.status_code == 200, first.text
    assert "summary_index" in first.json()
    assert harness.reads == 1
    assert second.content == first.content
    assert computed[0][3] == {"entity_count": 1, "cohort_projection": True}
    assert harness.disclosures == computed


def test_stored_cohort_bytes_are_the_bytes_the_route_returns_without_the_cache(
    admin_client: TestClient, project: Project, cohort: tuple[Harness, Entity], monkeypatch
) -> None:
    _post(admin_client, project)
    stored = _post(admin_client, project)
    monkeypatch.setattr(settings, "read_cache_enabled", False)

    uncached = _post(admin_client, project)

    assert "etag" in stored.headers and "etag" not in uncached.headers
    assert stored.content == uncached.content


def test_every_field_of_the_cohort_request_is_part_of_the_key() -> None:
    """A field added to the request models changes the key without anyone listing it."""
    from starlette.requests import Request

    from backend.api.ontology.entity_batch_models import (
        SnapshotBatchRequest,
        TimeSeriesCohortRequest,
    )
    from backend.api.ontology.entity_cohort_cache import cohort_spec

    request = Request({"type": "http", "query_string": b"project_id=p", "headers": []})
    body = SnapshotBatchRequest.model_validate(BODY)
    spec = cohort_spec(request, body)["body"]

    assert set(spec) == set(SnapshotBatchRequest.model_fields)
    assert set(spec["cohort"]) == set(TimeSeriesCohortRequest.model_fields)
    assert set(spec["history_summary"]) == set(HistorySummaryRequest.model_fields)
    for change in (
        {"cohort": {**BODY["cohort"], "limit": 7}},
        {"cohort": {**BODY["cohort"], "view": "summary"}},
        {"property_names": ["points", "games"]},
        {"as_of": "2025-06-01T00:00:00Z"},
        {"history_summary": {**SUMMARY, "timestamp_mode": "bounds"}},
    ):
        assert cohort_spec(request, SnapshotBatchRequest.model_validate({**BODY, **change})) != {
            "query": [("project_id", "p")],
            "body": spec,
        }
