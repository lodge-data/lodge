"""A wider projection can answer only an exactly matching, current window subset."""

import json
import uuid
from dataclasses import replace
from datetime import UTC, datetime

import fakeredis
import pytest

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.modules.ontology.timeseries import summary_projection, summary_window_projection
from backend.modules.ontology.timeseries.summary import HistorySummaryRequest
from backend.modules.ontology.timeseries.summary_cached_types import CachedCohortIndex
from backend.modules.ontology.timeseries.summary_descriptor import (
    build_descriptor,
    shape_description,
)
from backend.modules.ontology.timeseries.summary_index import (
    build_summary_index,
    render_summary_index,
)
from backend.modules.ontology.timeseries.summary_result_cache import (
    SummaryCacheContext,
    context_for_shape,
)
from backend.modules.ontology.timeseries.summary_snapshot_store import summary_shape_id
from backend.modules.ontology.timeseries.summary_subset_index import index_shape, unindex_shape
from backend.modules.ontology.timeseries.summary_transitions import render_summary_transitions
from backend.tests.support.worker_job_helpers import client as redis_fixture


def _request():
    return HistorySummaryRequest.model_validate(
        {
            "start": "2025-01-01T00:00:00Z",
            "end": "2025-03-31T00:00:00Z",
            "anchor_property": "score",
            "group_by": ["position"],
            "timestamp_mode": "none",
            "include_source_refs": False,
            "value_fields": ["last"],
            "windows": [
                {"key": "one", "start": "2025-01-01T00:00:00Z", "end": "2025-01-31T00:00:00Z"},
                {"key": "two", "start": "2025-02-01T00:00:00Z", "end": "2025-02-28T00:00:00Z"},
                {"key": "three", "start": "2025-03-01T00:00:00Z", "end": "2025-03-31T00:00:00Z"},
            ],
            "projection": {
                "measures": [
                    "entity_count",
                    "window_entity_count",
                    "group_count",
                    "observation_count",
                    "group_change_count",
                ]
            },
        }
    )


@pytest.fixture
def ready(monkeypatch):
    client = fakeredis.FakeRedis()
    monkeypatch.setattr(summary_projection, "_client", lambda: client)
    project, tenant = uuid.uuid4(), uuid.uuid4()
    context = SummaryCacheContext(
        "current",
        stable_prefix="shape",
        revision="revision-1",
        project_id=project,
        tenant_id=tenant,
        open_inputs=True,
    )
    filters = {"position": ["F", "G"]}
    dimensions = {
        "cohort_entity_type": "person",
        "cohort_property_filters": [],
        "cohort_group_filters": filters,
    }
    broad = _request()
    narrow = broad.model_copy(update={"windows": [broad.windows[0], broad.windows[2]]})
    names = ["score", "position"]
    broad_context = context_for_shape(
        context, property_names=frozenset(names), request=broad, shape_dimensions=dimensions
    )
    shape_id = summary_shape_id(broad_context.stable_prefix, None)
    descriptor = build_descriptor(
        shape_id=shape_id,
        stable_prefix=broad_context.stable_prefix,
        tenant_id=tenant,
        project_id=project,
        branch_id=None,
        open_inputs=True,
        property_names=names,
        request=broad,
        group_filters=filters,
        shape_dimensions=dimensions,
    )
    shape = shape_description(summary_window_projection.parse_descriptor(descriptor))
    client.set(summary_window_projection._descriptor_key(shape_id), json.dumps(descriptor), ex=60)
    client.zadd(summary_projection._LAST_READ_INDEX, {shape_id: 1})
    index_shape(client, shape_id, shape, ttl_seconds=60)
    first, middle, last = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()

    def row(window, position):
        return {
            "window": window,
            "group": {"position": position},
            "observation_count": 1,
            "values": {},
        }

    summaries = {
        first: [row("one", "G"), row("three", "F")],
        middle: [row("two", "G")],
        last: [row("three", "G")],
    }
    index = CachedCohortIndex(build_summary_index(summaries, broad), "revision-1", True)
    monkeypatch.setattr(
        summary_window_projection,
        "read_cached_cohort_index",
        lambda candidate, *, session: index if candidate.prefix == broad_context.prefix else None,
    )
    return client, context, broad, narrow, names, dimensions, shape_id, descriptor, shape, summaries


def _read(ready, *, context=None, request=None, names=None, dimensions=None):
    _, original, _, narrow, original_names, original_dimensions, *_ = ready
    return summary_window_projection.read_window_projection(
        None,
        context or original,
        request or narrow,
        names or original_names,
        dimensions or original_dimensions,
    )


def test_narrow_index_matches_an_independently_built_projection(ready):
    _, _, _, narrow, _, _, _, _, _, summaries = ready
    cached = _read(ready)
    assert cached is not None and cached.fresh and cached.revision == "revision-1"
    expected = {
        owner: [row for row in rows if row["window"] in {"one", "three"}]
        for owner, rows in summaries.items()
    }
    expected = {owner: rows for owner, rows in expected.items() if rows}
    expected_index = build_summary_index(expected, narrow)
    assert cached.index == expected_index
    assert render_summary_index(cached.index, narrow, set(expected)) == render_summary_index(
        expected_index, narrow, set(expected)
    )


@pytest.mark.parametrize("boundary", ["start", "end", "between_windows"])
def test_changed_envelope_cannot_reuse_a_broader_index(ready, boundary):
    _, _, _, narrow, *_ = ready
    if boundary == "start":
        narrow = narrow.model_copy(update={"start": datetime(2025, 1, 15, tzinfo=UTC)})
    elif boundary == "end":
        narrow = narrow.model_copy(update={"end": datetime(2025, 3, 15, tzinfo=UTC)})
    else:
        narrow = narrow.model_copy(
            update={"end": datetime(2025, 2, 1, tzinfo=UTC), "windows": narrow.windows[:1]}
        )
    assert _read(ready, request=narrow) is None


@pytest.mark.parametrize(
    "change", ["tenant", "project", "branch", "filters", "properties", "window", "envelope"]
)
def test_reuse_rejects_different_scope_or_inputs(ready, change):
    _, context, _, narrow, names, dimensions, *_ = ready
    context_change = {
        "tenant": {"tenant_id": uuid.uuid4()},
        "project": {"project_id": uuid.uuid4()},
    }.get(change, {})
    if change == "filters":
        dimensions = {**dimensions, "cohort_group_filters": {"position": ["G"]}}
    if change == "properties":
        names = ["score", "position", "other"]
    if change == "window":
        altered = narrow.windows[0].model_copy(update={"end": datetime(2025, 1, 30, tzinfo=UTC)})
        narrow = narrow.model_copy(update={"windows": [altered, narrow.windows[1]]})
    if change == "envelope":
        narrow = narrow.model_copy(update={"start": datetime(2024, 12, 31, tzinfo=UTC)})
    with selected_branch_scope(uuid.uuid4() if change == "branch" else None):
        assert (
            _read(
                ready,
                context=replace(context, **context_change),
                request=narrow,
                names=names,
                dimensions=dimensions,
            )
            is None
        )


@pytest.mark.parametrize(
    "change",
    [
        "restricted",
        "read_only",
        "no_revision",
        "no_stable_key",
        "stale",
        "wrong_revision",
        "corrupt",
        "unknown_metadata",
        "missing_groups",
        "invalid_count",
        "unknown_window_metadata",
    ],
)
def test_reuse_fails_closed_without_a_current_complete_open_index(ready, monkeypatch, change):
    _, context, *_ = ready
    if change == "restricted":
        context = replace(context, open_inputs=False)
    elif change == "read_only":
        context = replace(context, read_only=True)
    elif change == "no_revision":
        context = replace(context, revision=None)
    elif change == "no_stable_key":
        context = replace(context, stable_prefix=None)
    else:
        index = CachedCohortIndex({"owners": {str(uuid.uuid4()): "invalid"}}, "revision-1", True)
        if change == "stale":
            index = CachedCohortIndex({"owners": {}}, "old", False)
        elif change == "wrong_revision":
            index = CachedCohortIndex({"owners": {}}, "old", True)
        elif change == "unknown_metadata":
            index = CachedCohortIndex({"owners": {}, "extra": {}}, "revision-1", True)
        elif change in {"missing_groups", "invalid_count", "unknown_window_metadata"}:
            window = {"groups": ["G"], "observation_count": 1}
            if change == "missing_groups":
                del window["groups"]
            elif change == "invalid_count":
                window["observation_count"] = -1
            else:
                window["extra"] = True
            index = CachedCohortIndex(
                {"owners": {str(uuid.uuid4()): {"one": window}}}, "revision-1", True
            )
        monkeypatch.setattr(
            summary_window_projection, "read_cached_cohort_index", lambda *a, **k: index
        )
    assert _read(ready, context=context) is None


def test_inconsistent_descriptor_cannot_cross_group_filters(ready):
    client, _, _, _, _, _, shape_id, descriptor, _, _ = ready
    descriptor["shape_dimensions"]["cohort_group_filters"] = {"position": ["different"]}
    client.set(summary_window_projection._descriptor_key(shape_id), json.dumps(descriptor))
    assert _read(ready) is None


def test_unwindowed_and_unmatched_transition_requests_do_not_reuse(ready):
    _, _, _, narrow, *_ = ready
    assert _read(ready, request=narrow.model_copy(update={"windows": []})) is None
    payload = narrow.model_dump()
    payload["value_fields"] = ["first", "last"]
    payload["projection"]["transitions"] = {
        "dimension": "position",
        "sequence": {"start": "score", "end": "score"},
    }
    transition = HistorySummaryRequest.model_validate(payload)
    assert _read(ready, request=transition) is None


def _transition_ready(ready, monkeypatch):
    client, context, broad, narrow, names, dimensions, _, _, _, original = ready
    payload = broad.model_dump()
    payload["value_fields"] = ["first", "last"]
    payload["projection"]["transitions"] = {
        "dimension": "position",
        "sequence": {"start": "score", "end": "score"},
        "values": ["position"],
        "rows": "all",
        "limit": 1,
    }
    broad = HistorySummaryRequest.model_validate(payload)
    narrow = broad.model_copy(update={"windows": [broad.windows[0], broad.windows[2]]})
    summaries = {
        owner: [
            {
                **row,
                "values": {"score": {"first": f"{number:02}", "last": f"{number:02}"}},
            }
            for number, row in enumerate(rows, start=1)
        ]
        for owner, rows in original.items()
    }
    first = next(owner for owner, rows in summaries.items() if len(rows) == 2)
    summaries[first].insert(
        1,
        {
            "window": "one",
            "group": {"position": "F"},
            "observation_count": 1,
            "values": {"score": {"first": "01.5", "last": "01.5"}},
        },
    )
    broad_context = context_for_shape(
        context, property_names=frozenset(names), request=broad, shape_dimensions=dimensions
    )
    shape_id = summary_shape_id(broad_context.stable_prefix, None)
    descriptor = build_descriptor(
        shape_id=shape_id,
        stable_prefix=broad_context.stable_prefix,
        tenant_id=context.tenant_id,
        project_id=context.project_id,
        branch_id=None,
        open_inputs=True,
        property_names=names,
        request=broad,
        group_filters=dimensions["cohort_group_filters"],
        shape_dimensions=dimensions,
    )
    client.set(summary_window_projection._descriptor_key(shape_id), json.dumps(descriptor), ex=60)
    client.zadd(summary_projection._LAST_READ_INDEX, {shape_id: 1})
    index_shape(
        client,
        shape_id,
        shape_description(summary_window_projection.parse_descriptor(descriptor)),
        ttl_seconds=60,
    )
    index = CachedCohortIndex(build_summary_index(summaries, broad), "revision-1", True)
    monkeypatch.setattr(
        summary_window_projection,
        "read_cached_cohort_index",
        lambda candidate, *, session: index if candidate.prefix == broad_context.prefix else None,
    )
    return broad, narrow, summaries, index


def test_transition_subset_matches_independent_counts_and_every_page(ready, monkeypatch):
    _, narrow, summaries, _ = _transition_ready(ready, monkeypatch)
    reused = _read(ready, request=narrow)
    assert reused is not None
    selected = {
        owner: [row for row in rows if row["window"] in {"one", "three"}]
        for owner, rows in summaries.items()
    }
    selected = {owner: rows for owner, rows in selected.items() if rows}
    expected = build_summary_index(selected, narrow)
    assert reused.index == expected
    # Restrict one owner and compare aggregate results and every paginated row.
    readable = {owner: "Name" for owner in list(selected)[:1]}
    assert render_summary_index(reused.index, narrow, set(readable)) == render_summary_index(
        expected, narrow, set(readable)
    )
    request = narrow
    pages = 0
    while True:
        actual = render_summary_transitions(reused.index, request, readable)
        assert actual == render_summary_transitions(expected, request, readable)
        assert render_summary_transitions(
            reused.index, request, readable, row_entities=set()
        ) == render_summary_transitions(expected, request, readable, row_entities=set())
        pages += 1
        if not actual["has_more"]:
            break
        projection = request.projection.model_copy(
            update={
                "transitions": request.transitions.model_copy(
                    update={"cursor": actual["next_cursor"]}
                )
            }
        )
        request = request.model_copy(update={"projection": projection})
    assert pages > 1


@pytest.mark.parametrize("damage", ["missing_members", "invalid_member", "invalid_values"])
def test_malformed_transition_index_is_not_reused(ready, monkeypatch, damage):
    _, narrow, _, index = _transition_ready(ready, monkeypatch)
    owner = next(iter(index.index["owners"].values()))
    window = owner["one"]
    if damage == "missing_members":
        del window["members"]
    elif damage == "invalid_member":
        window["members"] = [["G"]]
    else:
        window["members"] = [["G", None, None, []]]
    assert _read(ready, request=narrow) is None


def test_scheduler_backfills_existing_shapes_and_forgetting_removes_the_index(ready):
    client, _, _, _, _, _, shape_id, descriptor, shape, _ = ready
    unindex_shape(client, shape_id, shape)
    assert summary_window_projection.find_window_candidates(client, shape) == []
    summary_window_projection.backfill_window_index([descriptor])
    assert summary_window_projection.find_window_candidates(client, shape) == [shape_id]
    unindex_shape(client, shape_id, shape)
    assert summary_window_projection.find_window_candidates(client, shape) == []


def test_scheduled_sweep_backfills_existing_projection_shapes(ready, monkeypatch):
    from backend.core.ops.tasks.system.ontology_summary_projections import (
        run_scheduled_ontology_summary_projection_refresh,
    )

    client, _, _, _, _, _, shape_id, descriptor, shape, _ = ready
    unindex_shape(client, shape_id, shape)
    monkeypatch.setattr(summary_projection, "collect_idle_shapes", lambda *_a: 0)
    monkeypatch.setattr(summary_projection, "registered_summary_shapes", lambda: [descriptor])
    monkeypatch.setattr(summary_projection, "collect_unserved_shapes", lambda _s, ds: ds)
    monkeypatch.setattr(summary_projection, "due_summary_shapes", lambda _s, _ds: [])
    assert run_scheduled_ontology_summary_projection_refresh(None) == 0
    assert summary_window_projection.find_window_candidates(client, shape) == [shape_id]


def test_cached_narrow_read_tracks_the_backing_broad_shape(ready, monkeypatch, activity_client):
    from backend.modules.ontology.timeseries import summary_read_activity

    shape_id = ready[6]
    monkeypatch.setattr(summary_read_activity, "cache_client", lambda: activity_client)
    activity_client.zadd(summary_projection._LAST_READ_INDEX, {shape_id: 1})
    with summary_read_activity.record_response_shapes(["narrow-response"]):
        assert _read(ready) is not None
    assert summary_read_activity.touch_cached_shape("narrow-response") is True
    assert activity_client.zscore(summary_projection._LAST_READ_INDEX, shape_id) > 1


@pytest.fixture
def activity_client():
    yield from redis_fixture.__wrapped__()
