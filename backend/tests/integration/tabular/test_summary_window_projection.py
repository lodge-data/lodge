"""Window reuse follows the existing cohort authorization and disclosure path."""

import json
from datetime import UTC, datetime

import fakeredis
import pytest

from backend.api.ontology import entity_cohort
from backend.modules.ontology.timeseries import summary_projection, summary_window_projection
from backend.modules.ontology.timeseries.summary import HistorySummaryRequest
from backend.modules.ontology.timeseries.summary_cached_types import CachedCohortIndex
from backend.modules.ontology.timeseries.summary_descriptor import (
    build_descriptor,
    shape_description,
)
from backend.modules.ontology.timeseries.summary_index import build_summary_index
from backend.modules.ontology.timeseries.summary_result_cache import (
    SummaryCacheContext,
    context_for_shape,
)
from backend.modules.ontology.timeseries.summary_snapshot_store import summary_shape_id
from backend.modules.ontology.timeseries.summary_subset_index import index_shape
from backend.tests.integration.tabular.test_read_cache_cohort import BODY, _packed, _post
from backend.tests.integration.tabular.test_read_cache_cohort import cohort as cohort
from backend.tests.support.guest_access import define_dimension, restrict_entity
from backend.tests.support.read_cache import commit_boundary

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def test_window_reuse_keeps_current_visibility_and_does_not_queue_a_new_shape(
    admin_client, db_session, project, cohort, monkeypatch
):
    harness, person = cohort
    broad = HistorySummaryRequest.model_validate(
        {
            "start": "2025-01-01T00:00:00Z",
            "end": "2025-12-31T00:00:00Z",
            "anchor_property": "points",
            "timestamp_mode": "none",
            "include_source_refs": False,
            "windows": [
                {"key": "first", "start": "2025-01-01T00:00:00Z", "end": "2025-06-30T00:00:00Z"},
                {"key": "second", "start": "2025-07-01T00:00:00Z", "end": "2025-12-31T00:00:00Z"},
            ],
            "projection": {
                "measures": ["entity_count", "window_entity_count", "observation_count"]
            },
        }
    )
    narrow = broad.model_copy(update={"windows": broad.windows[:1]})
    context = SummaryCacheContext(
        "narrow",
        stable_prefix="narrow",
        revision="revision-1",
        project_id=project.id,
        tenant_id=project.tenant_id,
        open_inputs=True,
    )
    dimensions = {
        "cohort_entity_type": "player",
        "cohort_property_filters": [],
        "cohort_group_filters": {},
    }
    broad_context = context_for_shape(
        context, property_names=frozenset({"points"}), request=broad, shape_dimensions=dimensions
    )
    shape_id = summary_shape_id(broad_context.stable_prefix, None)
    descriptor = build_descriptor(
        shape_id=shape_id,
        stable_prefix=broad_context.stable_prefix,
        tenant_id=project.tenant_id,
        project_id=project.id,
        branch_id=None,
        open_inputs=True,
        property_names=["points"],
        request=broad,
        group_filters={},
        shape_dimensions=dimensions,
    )
    client = fakeredis.FakeRedis()
    client.set(summary_window_projection._descriptor_key(shape_id), json.dumps(descriptor), ex=60)
    client.zadd(summary_projection._LAST_READ_INDEX, {shape_id: 1})
    index_shape(
        client,
        shape_id,
        shape_description(summary_window_projection.parse_descriptor(descriptor)),
        ttl_seconds=60,
    )
    rows = _packed(person.id)[person.id]
    summaries = {person.id: [{**rows[0], "window": "first"}, {**rows[0], "window": "second"}]}
    index = CachedCohortIndex(build_summary_index(summaries, broad), "revision-1", True)
    monkeypatch.setattr(summary_projection, "_client", lambda: client)
    monkeypatch.setattr(entity_cohort, "summary_cache_context", lambda *a, **k: context)
    monkeypatch.setattr(entity_cohort, "read_cached_cohort_index", lambda *a, **k: None)
    monkeypatch.setattr(
        summary_window_projection, "read_cached_cohort_index", lambda *a, **k: index
    )
    monkeypatch.setattr(
        entity_cohort, "register_summary_shape", lambda *a, **k: pytest.fail("narrow shape queued")
    )
    body = {
        **BODY,
        "cohort": {"entity_type": "player", "view": "summary"},
        "history_summary": narrow.model_dump(mode="json"),
    }
    first = _post(admin_client, project, body)
    assert first.status_code == 200
    assert first.json()["summary_index"]["measures"] == {
        "entity_count": 1,
        "window_entity_count": 1,
        "observation_count": 2,
    }
    assert harness.reads == 1 and len(harness.disclosures) == 1

    dimension = define_dimension(db_session, project, "visibility", ["staff"])
    restrict_entity(db_session, dimension, person.id, "staff")
    db_session.commit()
    commit_boundary(db_session)
    restricted = _post(
        admin_client, project, {**body, "as_of": datetime(2025, 6, 29, tzinfo=UTC).isoformat()}
    )
    assert restricted.status_code == 200
    assert restricted.json()["summary_index"]["measures"]["entity_count"] == 0
    assert len(harness.disclosures) == 2


def test_transition_window_reuse_applies_current_visibility(
    admin_client, db_session, project, cohort, monkeypatch
):
    harness, person = cohort
    broad = HistorySummaryRequest.model_validate(
        {
            "start": "2025-01-01T00:00:00Z",
            "end": "2025-12-31T00:00:00Z",
            "anchor_property": "points",
            "group_by": ["points"],
            "timestamp_mode": "none",
            "value_fields": ["first", "last"],
            "include_source_refs": False,
            "windows": [
                {"key": "first", "start": "2025-01-01T00:00:00Z", "end": "2025-04-30T00:00:00Z"},
                {"key": "second", "start": "2025-05-01T00:00:00Z", "end": "2025-08-31T00:00:00Z"},
                {"key": "third", "start": "2025-09-01T00:00:00Z", "end": "2025-12-31T00:00:00Z"},
            ],
            "projection": {
                "measures": ["entity_count"],
                "transitions": {
                    "dimension": "points",
                    "sequence": {"start": "points", "end": "points"},
                    "rows": "all",
                },
            },
        }
    )
    narrow = broad.model_copy(update={"windows": [broad.windows[0], broad.windows[2]]})
    context = SummaryCacheContext(
        "narrow",
        stable_prefix="narrow",
        revision="revision-1",
        project_id=project.id,
        tenant_id=project.tenant_id,
        open_inputs=True,
    )
    dimensions = {
        "cohort_entity_type": "player",
        "cohort_property_filters": [],
        "cohort_group_filters": {},
    }
    broad_context = context_for_shape(
        context, property_names=frozenset({"points"}), request=broad, shape_dimensions=dimensions
    )
    shape_id = summary_shape_id(broad_context.stable_prefix, None)
    descriptor = build_descriptor(
        shape_id=shape_id,
        stable_prefix=broad_context.stable_prefix,
        tenant_id=project.tenant_id,
        project_id=project.id,
        branch_id=None,
        open_inputs=True,
        property_names=["points"],
        request=broad,
        group_filters={},
        shape_dimensions=dimensions,
    )
    client = fakeredis.FakeRedis()
    client.set(summary_window_projection._descriptor_key(shape_id), json.dumps(descriptor), ex=60)
    client.zadd(summary_projection._LAST_READ_INDEX, {shape_id: 1})
    index_shape(
        client,
        shape_id,
        shape_description(summary_window_projection.parse_descriptor(descriptor)),
        ttl_seconds=60,
    )
    row = _packed(person.id)[person.id][0]
    summaries = {
        person.id: [
            {**row, "window": key, "group": {"points": n}}
            for n, key in enumerate(("first", "second", "third"), 1)
        ]
    }
    index = CachedCohortIndex(build_summary_index(summaries, broad), "revision-1", True)
    monkeypatch.setattr(summary_projection, "_client", lambda: client)
    monkeypatch.setattr(entity_cohort, "summary_cache_context", lambda *a, **k: context)
    monkeypatch.setattr(entity_cohort, "read_cached_cohort_index", lambda *a, **k: None)
    monkeypatch.setattr(
        summary_window_projection, "read_cached_cohort_index", lambda *a, **k: index
    )
    monkeypatch.setattr(
        entity_cohort, "register_summary_shape", lambda *a, **k: pytest.fail("narrow shape queued")
    )
    body = {
        **BODY,
        "cohort": {"entity_type": "player", "view": "summary"},
        "history_summary": narrow.model_dump(mode="json"),
    }
    first = _post(admin_client, project, body)
    assert first.status_code == 200
    assert first.json()["summary_index"]["measures"]["entity_count"] == 1
    assert first.json()["summary_transitions"]["pairs"][0]["moved"] == 1
    assert harness.reads == 1 and len(harness.disclosures) == 1
    dimension = define_dimension(db_session, project, "visibility", ["staff"])
    restrict_entity(db_session, dimension, person.id, "staff")
    db_session.commit()
    commit_boundary(db_session)
    restricted = _post(admin_client, project, body)
    assert restricted.status_code == 200
    assert restricted.json()["summary_index"]["measures"]["entity_count"] == 0
    assert restricted.json()["summary_transitions"]["pairs"][0]["moved"] == 0
    assert len(harness.disclosures) == 2
