from __future__ import annotations

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace

import fakeredis
import pytest

from backend.core.ontology.branch_scope import current_project_branch_id, selected_branch_scope
from backend.modules.ontology.timeseries import summary_projection, summary_subset_proof
from backend.modules.ontology.timeseries.summary import HistorySummaryRequest
from backend.modules.ontology.timeseries.summary_result_cache import SummaryCacheContext


@pytest.fixture(autouse=True)
def _without_superset_serving(monkeypatch) -> None:
    """These tests pin registration and refresh; the superset index and slices have their own."""
    monkeypatch.setattr(summary_projection, "index_shape", lambda *args, **kwargs: None)
    monkeypatch.setattr(summary_projection, "ensure_slices", lambda *args, **kwargs: None)
    monkeypatch.setattr(summary_projection, "publish_slices", lambda *args, **kwargs: None)


def _request() -> HistorySummaryRequest:
    return HistorySummaryRequest(
        start=datetime(2020, 1, 1, tzinfo=UTC),
        end=datetime(2020, 12, 31, tzinfo=UTC),
        anchor_property="role",
        windows=[
            {"key": "early", "start": "2020-01-01T00:00:00Z", "end": "2020-06-30T00:00:00Z"},
            {"key": "late", "start": "2020-07-01T00:00:00Z", "end": "2020-12-31T00:00:00Z"},
        ],
    )


def test_registered_shape_is_declarative_and_round_trips(monkeypatch) -> None:
    client = fakeredis.FakeRedis()
    monkeypatch.setattr(summary_projection, "_client", lambda: client)
    context = SummaryCacheContext(
        "current", stable_prefix="ontology:timeseries-summary:v12:t:p:shape:abc"
    )
    project_id = uuid.uuid4()
    summary_projection.register_summary_shape(
        context,
        tenant_id=None,
        project_id=project_id,
        branch_id=None,
        property_names=["role"],
        request=_request(),
        group_filters={},
        shape_dimensions={"cohort_entity_type": "person"},
    )

    descriptors = summary_projection.registered_summary_shapes()
    assert len(descriptors) == 1
    assert descriptors[0]["project_id"] == str(project_id)
    assert descriptors[0]["request"]["windows"][0]["key"] == "early"
    assert descriptors[0]["shape_dimensions"] == {"cohort_entity_type": "person"}


def test_current_verified_reads_do_not_enqueue_but_missing_or_changed_state_does(monkeypatch):
    client = fakeredis.FakeRedis()
    sent = []
    monkeypatch.setattr(summary_projection, "_client", lambda: client)
    monkeypatch.setattr(summary_projection, "queue_summary_shape_refresh", sent.append)
    project_id = uuid.uuid4()
    context = SummaryCacheContext("current", stable_prefix="shape", revision="r1")

    def register(*, current=True, current_context=context):
        summary_projection.register_summary_shape(
            current_context,
            tenant_id=None,
            project_id=project_id,
            branch_id=None,
            property_names=["role"],
            request=_request(),
            group_filters={},
            shape_dimensions={},
            current_serving_state=current,
        )

    register()  # A warm cache alone does not prove its durable snapshot exists.
    assert len(sent) == 1
    shape_id = sent[0]["_shape_id"]
    client.set(summary_projection.state_keys(shape_id)[0], "r1")
    sent.clear()
    for _ in range(20):
        register()
    assert sent == []
    assert client.zscore(summary_projection._LAST_READ_INDEX, shape_id) is not None

    register(current=False)  # Redis loss or a stale/missing result must rebuild.
    register(current_context=SummaryCacheContext("new", stable_prefix="shape", revision="r2"))
    register(current_context=SummaryCacheContext("unknown", stable_prefix="shape"))
    assert len(sent) == 3


def test_registered_shape_identity_isolated_by_branch_and_project(monkeypatch) -> None:
    client = fakeredis.FakeRedis()
    monkeypatch.setattr(summary_projection, "_client", lambda: client)
    first_project = uuid.uuid4()
    second_project = uuid.uuid4()
    first_branch = uuid.uuid4()
    second_branch = uuid.uuid4()
    tenant_id = uuid.uuid4()

    for project_id, branch_id in (
        (first_project, first_branch),
        (first_project, second_branch),
        (second_project, first_branch),
    ):
        summary_projection.register_summary_shape(
            SummaryCacheContext(
                "current",
                stable_prefix=(
                    f"ontology:timeseries-summary:v12:{tenant_id}:{project_id}:shape:abc"
                ),
            ),
            tenant_id=tenant_id,
            project_id=project_id,
            branch_id=branch_id,
            property_names=["role"],
            request=_request(),
            group_filters={},
            shape_dimensions={"cohort_entity_type": "person"},
        )

    assert client.zcard(summary_projection._REGISTRY_INDEX) == 3
    assert len(summary_projection.registered_summary_shapes()) == 3


def test_queue_refresh_is_stamped_with_descriptor_branch(monkeypatch) -> None:
    branch_id = uuid.uuid4()
    observed: list[uuid.UUID | None] = []
    client = SimpleNamespace(
        get=lambda *_args: None,
        set=lambda *_args, **_kwargs: True,
        zadd=lambda *_args, **_kwargs: None,
        delete=lambda *_args, **_kwargs: None,
    )
    monkeypatch.setattr(summary_projection, "_client", lambda: client)

    from backend.workers.ontology_summary import refresh_summary_projection

    monkeypatch.setattr(
        refresh_summary_projection,
        "send_with_options",
        lambda **_kwargs: observed.append(current_project_branch_id()),
    )

    assert summary_projection.queue_summary_shape_refresh(
        {"_shape_id": "shape", "branch_id": str(branch_id), "tenant_id": None}
    )
    assert observed == [branch_id]
    assert current_project_branch_id() is None


def test_refresh_lock_is_isolated_by_ambient_branch() -> None:
    context = SummaryCacheContext("current", stable_prefix="stable")
    first_branch = uuid.uuid4()
    second_branch = uuid.uuid4()

    with selected_branch_scope(first_branch):
        first = summary_projection._refresh_lock_key(context)
    with selected_branch_scope(second_branch):
        second = summary_projection._refresh_lock_key(context)

    assert first != second


@pytest.mark.parametrize(
    ("property_names", "expected_chunk"),
    [(["role"], 1000), (["role", *[f"measure_{i}" for i in range(8)]], 250)],
)
def test_refresh_coalesces_and_builds_windows_off_request_path(
    monkeypatch, property_names, expected_chunk
) -> None:
    owner_id = uuid.uuid4()
    source = SimpleNamespace(source_ref_id=uuid.uuid4())
    client = SimpleNamespace(
        set=lambda _key, _value, **_kwargs: True,
        eval=lambda *_args: 1,
    )
    context = SummaryCacheContext("current", stable_prefix="stable", revision="r1")
    writes = []
    discovered = []
    aggregate_calls = []
    monkeypatch.setattr(summary_projection, "_client", lambda: client)
    monkeypatch.setattr(summary_projection, "record_verified", lambda *_a, **_k: None)
    monkeypatch.setattr(summary_projection, "summary_cache_context", lambda *_a, **_k: context)
    monkeypatch.setattr(
        summary_projection, "read_cached_cohort_projection", lambda _context, **_k: None
    )
    monkeypatch.setattr(
        summary_projection,
        "discover_cached_cohort_sources",
        lambda _session, **kwargs: (
            discovered.append([window.key for window in kwargs["request"].windows]) or [source]
        ),
    )
    monkeypatch.setattr(
        summary_projection,
        "summarize_cached_cohort",
        lambda _session, **kwargs: (
            aggregate_calls.append((kwargs["request"], kwargs["chunk_size"]))
            or {owner_id: [{"window": window.key} for window in kwargs["request"].windows]}
        ),
    )
    monkeypatch.setattr(
        summary_projection,
        "write_cached_cohort_summaries",
        lambda _context, values, **_kwargs: writes.append(values) or True,
    )

    descriptor = {
        "tenant_id": None,
        "project_id": str(uuid.uuid4()),
        "branch_id": None,
        "property_names": property_names,
        "request": _request().model_dump(mode="json"),
        "group_filters": {},
        "shape_dimensions": {"cohort_entity_type": "person"},
    }
    assert (
        summary_projection.refresh_summary_shape(SimpleNamespace(commit=lambda: None), descriptor)
        is True
    )
    assert discovered == [["early", "late"]]
    assert len(aggregate_calls) == 1
    assert aggregate_calls[0][1] == expected_chunk
    assert [item["window"] for item in writes[0][owner_id]] == ["early", "late"]


def test_refresh_pages_sources_once_for_all_windows_before_aggregating(monkeypatch) -> None:
    owner_id = uuid.uuid4()
    first_page = [
        SimpleNamespace(source_ref_id=uuid.UUID(int=1)),
        SimpleNamespace(source_ref_id=uuid.UUID(int=2)),
    ]
    second_page = [SimpleNamespace(source_ref_id=uuid.UUID(int=3))]
    client = SimpleNamespace(
        set=lambda _key, _value, **_kwargs: True,
        eval=lambda *_args: 1,
    )
    context = SummaryCacheContext("current", stable_prefix="stable", revision="r1")
    discovered: list[tuple[list[str], uuid.UUID | None, int | None]] = []
    aggregate_sources = []
    monkeypatch.setattr(summary_projection, "_client", lambda: client)
    monkeypatch.setattr(summary_projection, "record_verified", lambda *_a, **_k: None)
    monkeypatch.setattr(summary_projection, "summary_cache_context", lambda *_a, **_k: context)
    monkeypatch.setattr(
        summary_projection, "read_cached_cohort_projection", lambda _context, **_k: None
    )
    monkeypatch.setattr(summary_subset_proof, "MAX_COHORT_SOURCES", 2)

    def discover(_session, **kwargs):
        window_keys = [window.key for window in kwargs["request"].windows]
        cursor = kwargs["source_id_after"]
        discovered.append((window_keys, cursor, kwargs["source_limit"]))
        return first_page if cursor is None else second_page

    monkeypatch.setattr(summary_projection, "discover_cached_cohort_sources", discover)
    monkeypatch.setattr(
        summary_projection,
        "summarize_cached_cohort",
        lambda _session, **kwargs: (
            aggregate_sources.append(kwargs["sources"])
            or {owner_id: [{"window": window.key} for window in kwargs["request"].windows]}
        ),
    )
    monkeypatch.setattr(summary_projection, "write_cached_cohort_summaries", lambda *_a, **_k: True)

    descriptor = {
        "tenant_id": None,
        "project_id": str(uuid.uuid4()),
        "branch_id": None,
        "property_names": ["role"],
        "request": _request().model_dump(mode="json"),
        "group_filters": {},
        "shape_dimensions": {"cohort_entity_type": "person"},
    }

    assert (
        summary_projection.refresh_summary_shape(SimpleNamespace(commit=lambda: None), descriptor)
        is True
    )
    assert discovered == [
        (["early", "late"], None, 2),
        (["early", "late"], uuid.UUID(int=2), 2),
    ]
    assert len(aggregate_sources) == 1
    assert [source.source_ref_id for source in aggregate_sources[0]] == [
        uuid.UUID(int=1),
        uuid.UUID(int=2),
        uuid.UUID(int=3),
    ]


def test_refresh_rejects_projection_above_configured_worker_bound(monkeypatch) -> None:
    sources = [SimpleNamespace(source_ref_id=uuid.UUID(int=value)) for value in range(1, 4)]
    client = SimpleNamespace(
        set=lambda _key, _value, **_kwargs: True,
        eval=lambda *_args: 1,
    )
    context = SummaryCacheContext("current", stable_prefix="stable", revision="r1")
    monkeypatch.setattr(summary_projection, "_client", lambda: client)
    monkeypatch.setattr(summary_projection, "summary_cache_context", lambda *_a, **_k: context)
    monkeypatch.setattr(
        summary_projection, "read_cached_cohort_projection", lambda _context, **_k: None
    )
    monkeypatch.setattr(summary_projection, "read_cached_cohort_index", lambda _context, **_k: None)
    monkeypatch.setattr(summary_subset_proof, "MAX_COHORT_SOURCES", 3)
    monkeypatch.setattr(
        summary_projection.settings,
        "ontology_summary_projection_max_sources",
        2,
    )
    monkeypatch.setattr(
        summary_projection,
        "discover_cached_cohort_sources",
        lambda *_a, **_k: sources,
    )
    descriptor = {
        "tenant_id": None,
        "project_id": str(uuid.uuid4()),
        "branch_id": None,
        "property_names": ["role"],
        "request": _request().model_dump(mode="json"),
        "group_filters": {},
        "shape_dimensions": {"cohort_entity_type": "person"},
    }

    with pytest.raises(ValueError, match="configured worker bound of 2"):
        summary_projection.refresh_summary_shape(SimpleNamespace(commit=lambda: None), descriptor)


def test_refresh_does_not_rebuild_when_another_worker_holds_lease(monkeypatch) -> None:
    client = SimpleNamespace(
        set=lambda _key, _value, **_kwargs: False,
        eval=lambda *_args: 0,
    )
    context = SummaryCacheContext("current", stable_prefix="stable", revision="r1")
    monkeypatch.setattr(summary_projection, "_client", lambda: client)
    monkeypatch.setattr(summary_projection, "summary_cache_context", lambda *_a, **_k: context)
    monkeypatch.setattr(
        summary_projection, "read_cached_cohort_projection", lambda _context, **_k: None
    )
    monkeypatch.setattr(
        summary_projection,
        "discover_cached_cohort_sources",
        lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("lease must coalesce")),
    )
    descriptor = {
        "tenant_id": None,
        "project_id": str(uuid.uuid4()),
        "branch_id": None,
        "property_names": ["role"],
        "request": _request().model_dump(mode="json"),
        "group_filters": {},
        "shape_dimensions": {"cohort_entity_type": "person"},
    }
    assert (
        summary_projection.refresh_summary_shape(SimpleNamespace(commit=lambda: None), descriptor)
        is False
    )


@pytest.mark.parametrize("changed_revision", [None, "r2"])
def test_open_input_refresh_does_not_publish_if_access_or_data_changes(
    monkeypatch, changed_revision
) -> None:
    initial = SummaryCacheContext(
        "current", stable_prefix="stable", revision="r1", open_inputs=True
    )
    changed = (
        SummaryCacheContext(
            "changed", stable_prefix="stable", revision=changed_revision, open_inputs=True
        )
        if changed_revision
        else None
    )
    states = iter([initial, changed])
    monkeypatch.setattr(
        summary_projection,
        "_client",
        lambda: SimpleNamespace(set=lambda *a, **k: True, eval=lambda *a: 1),
    )
    monkeypatch.setattr(summary_projection, "summary_cache_context", lambda *a, **k: next(states))
    monkeypatch.setattr(summary_projection, "read_cached_cohort_index", lambda *a, **k: None)
    monkeypatch.setattr(summary_projection, "read_cached_cohort_projection", lambda *a, **k: None)
    monkeypatch.setattr(summary_projection, "discover_cached_cohort_sources", lambda *a, **k: [])
    monkeypatch.setattr(summary_projection, "summarize_cached_cohort", lambda *a, **k: {})
    monkeypatch.setattr(
        summary_projection,
        "write_cached_cohort_summaries",
        lambda *a, **k: pytest.fail("changed inputs must not be published"),
    )
    descriptor = {
        "tenant_id": None,
        "project_id": str(uuid.uuid4()),
        "branch_id": None,
        "open_inputs": True,
        "property_names": ["role"],
        "request": _request().model_dump(mode="json"),
        "group_filters": {},
        "shape_dimensions": {"cohort_entity_type": "person"},
    }
    assert (
        summary_projection.refresh_summary_shape(SimpleNamespace(commit=lambda: None), descriptor)
        is False
    )


def test_scheduled_refresh_queues_only_registered_bounded_shapes(monkeypatch) -> None:
    from backend.core.ops.tasks.system import ontology_summary_projections

    descriptors = [
        {"_shape_id": "one"},
        {"_shape_id": "two"},
        {"_shape_id": "already-queued"},
    ]
    observed: list[dict[str, str]] = []
    monkeypatch.setattr(
        summary_projection,
        "registered_summary_shapes",
        lambda: descriptors,
    )
    monkeypatch.setattr(summary_projection, "collect_idle_shapes", lambda _session: 0)
    monkeypatch.setattr(summary_projection, "due_summary_shapes", lambda _session, items: items)
    monkeypatch.setattr(
        summary_projection,
        "queue_summary_shape_refresh",
        lambda descriptor: (
            observed.append(descriptor) or descriptor["_shape_id"] != "already-queued"
        ),
    )

    queued = ontology_summary_projections.run_scheduled_ontology_summary_projection_refresh(
        SimpleNamespace()
    )

    assert queued == 2
    assert observed == descriptors
