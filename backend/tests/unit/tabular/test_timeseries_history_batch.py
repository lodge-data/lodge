"""Complete batch histories use grouped ontology source reads."""

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from backend.modules.ontology.timeseries import history_batch as module
from backend.modules.ontology.timeseries.sql import TimeSeriesReadError


def _snapshot(entity_id, *, first=2006, last=2026):
    return SimpleNamespace(
        entity_id=entity_id,
        values=[
            SimpleNamespace(
                property_name="role",
                first_observed_at=datetime(first, 1, 1, tzinfo=UTC),
                last_observed_at=datetime(last, 1, 1, tzinfo=UTC),
            )
        ],
    )


def _ref(entity_id, table_id, suffix):
    return SimpleNamespace(
        id=uuid.uuid4(),
        entity_id=entity_id,
        property_name="role",
        datatable_id=table_id,
        timestamp_column="played_at",
        value_type="string",
        suffix=suffix,
    )


def test_native_histories_are_one_bounded_read(monkeypatch):
    project_id = uuid.uuid4()
    entities = [SimpleNamespace(id=uuid.uuid4(), project_id=project_id) for _ in range(12)]
    rows = [
        SimpleNamespace(
            entity_id=entity.id,
            project_id=project_id,
            property_name="role",
            value="Coach",
            observed_at=datetime(2026, 1, 1, tzinfo=UTC),
            valid_from=datetime(2020, 1, 1, tzinfo=UTC),
            valid_to=None,
        )
        for entity in entities
    ]
    calls = []
    monkeypatch.setattr(
        module, "list_direct_observations", lambda _s, **kw: calls.append(kw) or rows
    )
    monkeypatch.setattr(module, "list_entity_timeseries_refs", lambda *_a, **_k: {})

    result = module.read_snapshot_histories(
        None,
        entities=entities,
        snapshots=[_snapshot(entity.id, first=2020) for entity in entities],
        tenant_id=None,
        property_names=frozenset({"role"}),
    )

    assert len(calls) == 1
    assert calls[0]["limit"] == module.MAX_HISTORY_POINTS + 1
    assert result[entities[-1].id]["role"][0]["value"] == "Coach"


def test_requested_window_bounds_native_and_cached_history(monkeypatch):
    entity = SimpleNamespace(id=uuid.uuid4(), project_id=uuid.uuid4())
    ref = _ref(entity.id, uuid.uuid4(), "one")
    start, end = datetime(2025, 1, 1, tzinfo=UTC), datetime(2025, 12, 31, tzinfo=UTC)
    calls = []
    monkeypatch.setattr(module, "list_direct_observations", lambda _s, **kw: calls.append(kw) or [])
    monkeypatch.setattr(module, "list_entity_timeseries_refs", lambda *_a, **_k: {entity.id: [ref]})
    monkeypatch.setattr(
        module,
        "load_cached_series",
        lambda *_a, **_k: {
            ref.id: SimpleNamespace(
                observed_at=[datetime(2024, 1, 1), datetime(2025, 6, 1), datetime(2026, 1, 1)],
                values=["Earlier", "Current", "Later"],
            )
        },
    )
    result = module.read_snapshot_histories(
        None,
        entities=[entity],
        snapshots=[_snapshot(entity.id)],
        tenant_id=None,
        property_names=frozenset({"role"}),
        start=start,
        end=end,
    )
    assert calls[0]["start"] == start
    assert calls[0]["end"] == end
    assert [point["value"] for point in result[entity.id]["role"]] == ["Current"]


def test_source_histories_group_compatible_refs_and_span_windows(monkeypatch):
    project_id, table_id = uuid.uuid4(), uuid.uuid4()
    entities = [SimpleNamespace(id=uuid.uuid4(), project_id=project_id) for _ in range(2)]
    refs = [_ref(entity.id, table_id, str(index)) for index, entity in enumerate(entities)]
    monkeypatch.setattr(module, "list_direct_observations", lambda *_a, **_k: [])
    monkeypatch.setattr(
        module,
        "list_entity_timeseries_refs",
        lambda *_a, **_k: {entity.id: [ref] for entity, ref in zip(entities, refs, strict=True)},
    )
    monkeypatch.setattr(module, "load_cached_series", lambda *_a, **_k: {})
    calls = []

    def read(_session, **kwargs):
        calls.append(kwargs)
        return (
            [
                {
                    "source_ref_id": str(ref.id),
                    "timestamp": datetime(2016, 1, 1, tzinfo=UTC),
                    "value": ref.suffix,
                }
                for ref in kwargs["refs"]
            ],
            False,
        )

    monkeypatch.setattr(module, "_read_ref_batch", read)
    result = module.read_snapshot_histories(
        None,
        entities=entities,
        snapshots=[_snapshot(entity.id) for entity in entities],
        tenant_id=None,
        property_names=frozenset({"role"}),
    )

    assert len(calls) == 3
    assert all(len(call["refs"]) == 2 for call in calls)
    assert all(call["end"] - call["start"] <= module.MAX_QUERY_SPAN["raw"] for call in calls)
    assert result[entities[0].id]["role"][0]["value"] == "0"
    assert result[entities[1].id]["role"][0]["value"] == "1"


def test_source_history_capacity_failure_is_explicit(monkeypatch):
    entity = SimpleNamespace(id=uuid.uuid4(), project_id=uuid.uuid4())
    ref = _ref(entity.id, uuid.uuid4(), "0")
    monkeypatch.setattr(module, "list_direct_observations", lambda *_a, **_k: [])
    monkeypatch.setattr(module, "list_entity_timeseries_refs", lambda *_a, **_k: {entity.id: [ref]})
    monkeypatch.setattr(module, "load_cached_series", lambda *_a, **_k: {})
    monkeypatch.setattr(module, "_read_ref_batch", lambda *_a, **_k: ([], True))

    with pytest.raises(TimeSeriesReadError, match="Complete histories"):
        module.read_snapshot_histories(
            None,
            entities=[entity],
            snapshots=[_snapshot(entity.id, first=2025)],
            tenant_id=None,
            property_names=frozenset({"role"}),
        )


def test_one_canonical_source_ref_is_returned_to_every_requested_owner(monkeypatch):
    project_id = uuid.uuid4()
    entities = [SimpleNamespace(id=uuid.uuid4(), project_id=project_id) for _ in range(2)]
    ref = _ref(entities[0].id, uuid.uuid4(), "shared")
    monkeypatch.setattr(module, "list_direct_observations", lambda *_a, **_k: [])
    monkeypatch.setattr(
        module,
        "list_entity_timeseries_refs",
        lambda *_a, **_k: {entity.id: [ref] for entity in entities},
    )
    monkeypatch.setattr(module, "load_cached_series", lambda *_a, **_k: {})
    monkeypatch.setattr(
        module,
        "_read_ref_batch",
        lambda *_a, **_k: (
            [
                {
                    "source_ref_id": str(ref.id),
                    "timestamp": datetime(2026, 1, 1, tzinfo=UTC),
                    "value": "Coach",
                }
            ],
            False,
        ),
    )

    result = module.read_snapshot_histories(
        None,
        entities=entities,
        snapshots=[_snapshot(entity.id, first=2026) for entity in entities],
        tenant_id=None,
        property_names=frozenset({"role"}),
    )

    assert all(result[entity.id]["role"][0]["value"] == "Coach" for entity in entities)


def test_native_capacity_failure_never_returns_partial_history(monkeypatch):
    monkeypatch.setattr(module, "MAX_HISTORY_POINTS", 1)
    monkeypatch.setattr(module, "list_direct_observations", lambda *_a, **_k: [None, None])
    with pytest.raises(TimeSeriesReadError, match="request fewer"):
        module.read_snapshot_histories(
            None, entities=[], snapshots=[], tenant_id=None, property_names=frozenset({"role"})
        )


def test_cached_histories_are_loaded_once_without_windowed_source_reads(monkeypatch):
    entity = SimpleNamespace(id=uuid.uuid4(), project_id=uuid.uuid4())
    ref = _ref(entity.id, uuid.uuid4(), "cached")
    monkeypatch.setattr(module, "list_direct_observations", lambda *_a, **_k: [])
    monkeypatch.setattr(module, "list_entity_timeseries_refs", lambda *_a, **_k: {entity.id: [ref]})
    cache_calls = []
    monkeypatch.setattr(
        module,
        "load_cached_series",
        lambda _session, **kwargs: (
            cache_calls.append(kwargs)
            or {
                ref.id: SimpleNamespace(
                    observed_at=[datetime(2010, 1, 1), datetime(2020, 1, 1)],
                    values=["Freshman", "Senior"],
                )
            }
        ),
    )
    monkeypatch.setattr(
        module,
        "_read_ref_batch",
        lambda *_a, **_k: pytest.fail("cached history must not scan its source table"),
    )

    result = module.read_snapshot_histories(
        None,
        entities=[entity],
        snapshots=[_snapshot(entity.id)],
        tenant_id=None,
        property_names=frozenset({"role"}),
    )

    assert len(cache_calls) == 1
    assert [point["value"] for point in result[entity.id]["role"]] == ["Freshman", "Senior"]


def test_duplicate_cached_sources_count_as_one_history_point(monkeypatch):
    entity = SimpleNamespace(id=uuid.uuid4(), project_id=uuid.uuid4())
    refs = [_ref(entity.id, uuid.uuid4(), suffix) for suffix in ("first", "duplicate")]
    observed_at = datetime(2020, 1, 1)
    monkeypatch.setattr(module, "MAX_HISTORY_POINTS", 1)
    monkeypatch.setattr(module, "list_direct_observations", lambda *_a, **_k: [])
    monkeypatch.setattr(module, "list_entity_timeseries_refs", lambda *_a, **_k: {entity.id: refs})
    monkeypatch.setattr(
        module,
        "load_cached_series",
        lambda *_a, **_k: {
            ref.id: SimpleNamespace(observed_at=[observed_at], values=[ref.suffix]) for ref in refs
        },
    )
    monkeypatch.setattr(
        module,
        "_read_ref_batch",
        lambda *_a, **_k: pytest.fail("cached history must not scan its source table"),
    )

    result = module.read_snapshot_histories(
        None,
        entities=[entity],
        snapshots=[_snapshot(entity.id)],
        tenant_id=None,
        property_names=frozenset({"role"}),
    )

    assert len(result[entity.id]["role"]) == 1
    assert result[entity.id]["role"][0]["source_ref_id"] == str(
        min(refs, key=lambda ref: str(ref.id)).id
    )


def test_distinct_cached_points_still_enforce_history_capacity(monkeypatch):
    entity = SimpleNamespace(id=uuid.uuid4(), project_id=uuid.uuid4())
    ref = _ref(entity.id, uuid.uuid4(), "cached")
    monkeypatch.setattr(module, "MAX_HISTORY_POINTS", 1)
    monkeypatch.setattr(module, "list_direct_observations", lambda *_a, **_k: [])
    monkeypatch.setattr(module, "list_entity_timeseries_refs", lambda *_a, **_k: {entity.id: [ref]})
    monkeypatch.setattr(
        module,
        "load_cached_series",
        lambda *_a, **_k: {
            ref.id: SimpleNamespace(
                observed_at=[datetime(2020, 1, 1), datetime(2021, 1, 1)],
                values=["Freshman", "Sophomore"],
            )
        },
    )

    with pytest.raises(TimeSeriesReadError, match="Complete histories"):
        module.read_snapshot_histories(
            None,
            entities=[entity],
            snapshots=[_snapshot(entity.id)],
            tenant_id=None,
            property_names=frozenset({"role"}),
        )
