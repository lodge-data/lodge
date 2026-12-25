from __future__ import annotations

import math
import threading
import uuid
from datetime import UTC, datetime
from types import SimpleNamespace

import fakeredis
import pytest

from backend.modules.ontology.timeseries import summary_redis_budget, summary_result_cache
from backend.modules.ontology.timeseries.summary import HistorySummaryRequest
from backend.modules.ontology.timeseries.summary_result_cache import SummaryCacheContext
from backend.modules.permissions.data_access import shared_reads


class _Pipeline:
    def __init__(self) -> None:
        self.commands: list[tuple[str, bytes, int]] = []
        self.executed = False

    def set(self, key: str, value: bytes, *, ex: int) -> None:
        self.commands.append((key, value, ex))

    def execute(self) -> None:
        self.executed = True


class _CohortClient:
    def __init__(self, value=None) -> None:
        self.value = value
        self.written: tuple[str, str, int] | None = None

    def get(self, _key: str):
        return self.value

    def set(self, key: str, value: str, *, ex: int) -> None:
        self.written = (key, value, ex)


@pytest.fixture(autouse=True)
def _unbounded_redis_budget(monkeypatch):
    """These tests use hand-rolled clients; the budget has its own tests."""
    def write(client, entries, *, ttl):
        if hasattr(client, "set"):
            for key, value in entries.items():
                client.set(key, value, ex=ttl)
        else:
            pipeline = client.pipeline(transaction=False)
            for key, value in entries.items():
                pipeline.set(key, value, ex=ttl)
            pipeline.execute()
        return True

    monkeypatch.setattr(summary_redis_budget, "write", write)


def test_summary_cache_treats_corrupt_or_wrong_shape_values_as_misses(monkeypatch) -> None:
    ids = [uuid.uuid4() for _ in range(4)]
    client = SimpleNamespace(
        mget=lambda _keys: [
            '[{"group":{},"values":{}}]',
            "not-json",
            '{"group":{}}',
            None,
        ]
    )
    monkeypatch.setattr(summary_result_cache, "_client", lambda: client)

    found, missing = summary_result_cache.read_cached_summaries(SummaryCacheContext("test"), ids)

    assert found == {ids[0]: [{"group": {}, "values": {}}]}
    assert missing == ids[1:]


def test_summary_cache_never_writes_non_finite_json(monkeypatch) -> None:
    pipeline = _Pipeline()
    client = SimpleNamespace(pipeline=lambda **_kwargs: pipeline)
    monkeypatch.setattr(summary_result_cache, "_client", lambda: client)

    summary_result_cache.write_cached_summaries(
        SummaryCacheContext("test"),
        {uuid.uuid4(): [{"values": {"points": {"mean": math.inf}}}]},
    )

    assert pipeline.executed is False
    assert pipeline.commands == []


def test_summary_cache_compresses_values_and_round_trips_them(monkeypatch) -> None:
    entity_id = uuid.uuid4()
    value = [{"group": {"team": "Wisconsin"}, "values": {"games": {"sum": 31}}}]
    pipeline = _Pipeline()
    client = SimpleNamespace(pipeline=lambda **_kwargs: pipeline)
    monkeypatch.setattr(summary_result_cache, "_client", lambda: client)

    summary_result_cache.write_cached_summaries(SummaryCacheContext("test"), {entity_id: value})

    assert pipeline.executed is True
    assert pipeline.commands[0][1].startswith(b"\x00LZ1")
    monkeypatch.setattr(
        summary_result_cache,
        "_client",
        lambda: SimpleNamespace(mget=lambda _keys: [pipeline.commands[0][1]]),
    )
    assert summary_result_cache.read_cached_summaries(SummaryCacheContext("test"), [entity_id]) == (
        {entity_id: value},
        [],
    )


def test_summary_cache_stores_only_requested_value_fields(monkeypatch) -> None:
    entity_id = uuid.uuid4()
    pipeline = _Pipeline()
    client = SimpleNamespace(pipeline=lambda **_kwargs: pipeline)
    monkeypatch.setattr(summary_result_cache, "_client", lambda: client)

    summary_result_cache.write_cached_summaries(
        SummaryCacheContext("test"),
        {
            entity_id: [
                {
                    "group": {},
                    "values": {"points": {"sum": 31, "mean": 15.5, "count": 2}},
                }
            ]
        },
        value_fields=["sum", "count"],
    )

    monkeypatch.setattr(
        summary_result_cache,
        "_client",
        lambda: SimpleNamespace(mget=lambda _keys: [pipeline.commands[0][1]]),
    )
    assert summary_result_cache.read_cached_summaries(SummaryCacheContext("test"), [entity_id]) == (
        {entity_id: [{"group": {}, "values": {"points": {"sum": 31, "count": 2}}}]},
        [],
    )


def test_packed_cohort_summary_cache_round_trips(monkeypatch) -> None:
    entity_id = uuid.uuid4()
    client = _CohortClient()
    monkeypatch.setattr(summary_result_cache, "_client", lambda: client)
    value = {entity_id: [{"group": {"team": "Wisconsin"}, "values": {"games": {"sum": 31}}}]}

    context = SummaryCacheContext("test")
    summary_result_cache.write_cached_cohort_summaries(context, value)
    assert client.written is not None
    client.value = client.written[1]

    assert summary_result_cache.read_cached_cohort_summaries(context) == value


def test_compact_cohort_index_publishes_with_complete_projection(monkeypatch) -> None:
    client = fakeredis.FakeRedis()
    monkeypatch.setattr(summary_result_cache, "_client", lambda: client)
    owner_id = uuid.uuid4()
    request = HistorySummaryRequest(
        start="2020-08-01T00:00:00Z",
        end="2021-07-31T23:59:59Z",
        anchor_property="gp",
        group_by=["teammarket"],
        windows=[
            {
                "key": "2020-21",
                "start": "2020-08-01T00:00:00Z",
                "end": "2021-07-31T23:59:59Z",
            }
        ],
        projection={"measures": ["entity_count"]},
    )
    context = SummaryCacheContext(
        "ontology:timeseries-summary:v12:t:p:r:shape",
        stable_prefix="ontology:timeseries-summary:v12:t:p:shape:shape",
        revision="r",
    )
    value = {
        owner_id: [
            {
                "window": "2020-21",
                "group": {"teammarket": "A"},
                "observation_count": 2,
                "values": {},
            }
        ]
    }
    summary_result_cache.write_cached_cohort_summaries(context, value, request=request)

    index = summary_result_cache.read_cached_cohort_index(context)
    assert index is not None
    assert str(owner_id) in index.index["owners"]
    assert index.fresh is True


def test_packed_cohort_summary_cache_stores_complete_empty_result(monkeypatch) -> None:
    client = _CohortClient()
    monkeypatch.setattr(summary_result_cache, "_client", lambda: client)

    context = SummaryCacheContext("test-empty")
    summary_result_cache.write_cached_cohort_summaries(context, {})

    assert client.written is not None
    client.value = client.written[1]
    assert summary_result_cache.read_cached_cohort_summaries(context) == {}


def test_packed_cohort_projection_falls_back_to_last_complete_revision(monkeypatch) -> None:
    client = fakeredis.FakeRedis()
    monkeypatch.setattr(summary_result_cache, "_client", lambda: client)
    owner_id = uuid.uuid4()
    old = SummaryCacheContext(
        "ontology:timeseries-summary:v12:t:p:old:shape",
        stable_prefix="ontology:timeseries-summary:v12:t:p:shape:shape",
        revision="old",
    )
    value = {owner_id: [{"group": {}, "values": {"games": {"count": 1}}}]}
    summary_result_cache.write_cached_cohort_summaries(old, value)

    current = SummaryCacheContext(
        "ontology:timeseries-summary:v12:t:p:new:shape",
        stable_prefix=old.stable_prefix,
        revision="new",
    )
    projection = summary_result_cache.read_cached_cohort_projection(
        current, expected_owner_ids={owner_id}
    )

    assert projection is not None
    assert projection.summaries == value
    assert projection.fresh is False
    assert projection.revision == "old"


def test_packed_cohort_projection_rejects_stale_owner_set(monkeypatch) -> None:
    client = fakeredis.FakeRedis()
    monkeypatch.setattr(summary_result_cache, "_client", lambda: client)
    owner_id = uuid.uuid4()
    other_owner_id = uuid.uuid4()
    old = SummaryCacheContext(
        "ontology:timeseries-summary:v12:t:p:old:shape",
        stable_prefix="ontology:timeseries-summary:v12:t:p:shape:shape",
        revision="old",
    )
    summary_result_cache.write_cached_cohort_summaries(
        old, {owner_id: [{"group": {}, "values": {}}]}
    )

    current = SummaryCacheContext(
        "ontology:timeseries-summary:v12:t:p:new:shape",
        stable_prefix=old.stable_prefix,
        revision="new",
    )
    assert (
        summary_result_cache.read_cached_cohort_projection(
            current, expected_owner_ids={owner_id, other_owner_id}
        )
        is None
    )


def test_summary_singleflight_waiter_observes_leader_completion() -> None:
    context = SummaryCacheContext(f"test-flight-{uuid.uuid4()}")
    result: list[bool] = []

    def waiter() -> None:
        with summary_result_cache.summary_singleflight(context) as leader:
            result.append(leader)

    with summary_result_cache.summary_singleflight(context) as leader:
        assert leader is True
        thread = threading.Thread(target=waiter)
        thread.start()
        assert result == []
    thread.join(timeout=1)

    assert not thread.is_alive()
    assert result == [False]


def test_summary_cache_reads_legacy_uncompressed_bytes(monkeypatch) -> None:
    entity_id = uuid.uuid4()
    value = [{"group": {}, "values": {}}]
    monkeypatch.setattr(
        summary_result_cache,
        "_client",
        lambda: SimpleNamespace(mget=lambda _keys: [b'[{"group":{},"values":{}}]']),
    )

    assert summary_result_cache.read_cached_summaries(SummaryCacheContext("test"), [entity_id]) == (
        {entity_id: value},
        [],
    )


def test_cohort_source_cache_round_trips_revision_scoped_ids(monkeypatch) -> None:
    rows = [(uuid.uuid4(), uuid.uuid4(), uuid.uuid4()) for _ in range(2)]
    client = _CohortClient()
    monkeypatch.setattr(summary_result_cache, "_client", lambda: client)

    context = SummaryCacheContext("test")
    summary_result_cache.write_cached_cohort_sources(context, rows)
    assert client.written is not None
    client.value = client.written[1]

    assert summary_result_cache.read_cached_cohort_sources(context) == rows


def test_summary_cache_batches_large_reads(monkeypatch) -> None:
    ids = [uuid.uuid4() for _ in range(5)]
    batches: list[list[str]] = []

    def mget(keys):
        batches.append(keys)
        return [None] * len(keys)

    monkeypatch.setattr(summary_result_cache, "_REDIS_BATCH_SIZE", 2)
    monkeypatch.setattr(summary_result_cache, "_client", lambda: SimpleNamespace(mget=mget))

    found, missing = summary_result_cache.read_cached_summaries(SummaryCacheContext("test"), ids)

    assert found == {}
    assert missing == ids
    assert [len(batch) for batch in batches] == [2, 2, 1]


@pytest.fixture
def unrestricted_summary_access(monkeypatch):
    from backend.modules.permissions.data_access import caller_dependence

    monkeypatch.setattr(shared_reads, "unrestricted_project_access", lambda *_: True)
    monkeypatch.setattr(caller_dependence, "summary_inputs_are_open", lambda *_: True)


def test_summary_cache_rejects_restricted_access_before_reading_sources(monkeypatch) -> None:
    monkeypatch.setattr(shared_reads, "unrestricted_project_access", lambda *_: False)
    request = HistorySummaryRequest(
        start=datetime(2025, 1, 1, tzinfo=UTC),
        end=datetime(2025, 12, 31, tzinfo=UTC),
        anchor_property="games",
    )
    assert (
        summary_result_cache.summary_cache_context(
            SimpleNamespace(),
            tenant_id=uuid.uuid4(),
            project_id=uuid.uuid4(),
            branch_id=None,
            property_names=frozenset({"games"}),
            request=request,
        )
        is None
    )


def test_open_input_cache_requires_current_access_proof_and_data_version(monkeypatch) -> None:
    from backend.modules.ontology.read_cache import fence
    from backend.modules.ontology.timeseries import summary_input_versions

    state = {"open": True, "version": "1.1", "own_writes": False, "triggers": True}
    source = {"mapping_id": uuid.uuid4(), "version": 1, "materialization_run_id": uuid.uuid4()}

    class Session:
        def execute(self, statement, *_args):
            if "lodge_summary_inputs_open" in str(statement):
                return SimpleNamespace(scalar_one=lambda: state["open"])
            return SimpleNamespace(mappings=lambda: SimpleNamespace(all=lambda: [source]))

    monkeypatch.setattr(shared_reads, "unrestricted_project_access", lambda *_: False)
    monkeypatch.setattr(summary_result_cache, "_has_direct_observations", lambda *a, **k: False)
    monkeypatch.setattr(
        summary_result_cache, "active_entity_graph_revision_id", lambda *a, **k: None
    )
    monkeypatch.setattr(
        fence,
        "read_fence",
        lambda *a, **k: SimpleNamespace(
            data_version=state["version"], own_writes=state["own_writes"], triggers_installed=True
        ),
    )
    monkeypatch.setattr(
        summary_input_versions, "summary_input_triggers_installed", lambda *_: state["triggers"]
    )
    request = HistorySummaryRequest(
        start=datetime(2025, 1, 1, tzinfo=UTC),
        end=datetime(2025, 12, 31, tzinfo=UTC),
        anchor_property="games",
        projection={"measures": ["entity_count"]},
    )
    args = dict(
        tenant_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        branch_id=None,
        property_names=frozenset({"games"}),
        request=request,
        allow_open_inputs=True,
    )
    first = summary_result_cache.summary_cache_context(Session(), **args)
    assert first is not None and first.open_inputs
    state["version"] = "2.2"
    second = summary_result_cache.summary_cache_context(Session(), **args)
    assert second is not None and second.prefix != first.prefix
    state["open"] = False
    assert summary_result_cache.summary_cache_context(Session(), **args) is None
    state["open"] = True
    state["triggers"] = False
    assert summary_result_cache.summary_cache_context(Session(), **args) is None
    state["triggers"] = True
    state["own_writes"] = True
    assert summary_result_cache.summary_cache_context(Session(), **args) is None


def test_summary_cache_shape_dimensions_partition_cohort_filters(
    monkeypatch, unrestricted_summary_access
) -> None:
    row = {
        "mapping_id": uuid.uuid4(),
        "version": 1,
        "materialization_run_id": uuid.uuid4(),
    }
    result = SimpleNamespace(mappings=lambda: SimpleNamespace(all=lambda: [row]))
    session = SimpleNamespace(execute=lambda *_args, **_kwargs: result)
    monkeypatch.setattr(summary_result_cache, "_has_direct_observations", lambda *a, **k: False)
    monkeypatch.setattr(
        summary_result_cache,
        "active_entity_graph_revision_id",
        lambda *a, **k: uuid.UUID(int=1),
    )
    request = HistorySummaryRequest(
        start=datetime(2025, 1, 1, tzinfo=UTC),
        end=datetime(2025, 12, 31, tzinfo=UTC),
        anchor_property="games",
    )

    first = summary_result_cache.summary_cache_context(
        session,
        tenant_id=uuid.UUID(int=2),
        project_id=uuid.UUID(int=3),
        branch_id=None,
        property_names=frozenset({"games"}),
        request=request,
        shape_dimensions={"market": ["Wisconsin"]},
    )
    second = summary_result_cache.summary_cache_context(
        session,
        tenant_id=uuid.UUID(int=2),
        project_id=uuid.UUID(int=3),
        branch_id=None,
        property_names=frozenset({"games"}),
        request=request,
        shape_dimensions={"market": ["Tennessee State"]},
    )

    assert first is not None and second is not None
    assert first.prefix != second.prefix


def test_summary_cache_partitions_entity_type_and_property_filters(
    monkeypatch, unrestricted_summary_access
) -> None:
    row = {
        "mapping_id": uuid.uuid4(),
        "version": 1,
        "materialization_run_id": uuid.uuid4(),
    }
    result = SimpleNamespace(mappings=lambda: SimpleNamespace(all=lambda: [row]))
    session = SimpleNamespace(execute=lambda *_args, **_kwargs: result)
    monkeypatch.setattr(summary_result_cache, "_has_direct_observations", lambda *a, **k: False)
    monkeypatch.setattr(
        summary_result_cache,
        "active_entity_graph_revision_id",
        lambda *a, **k: uuid.UUID(int=1),
    )
    request = HistorySummaryRequest(
        start=datetime(2025, 1, 1, tzinfo=UTC),
        end=datetime(2025, 12, 31, tzinfo=UTC),
        anchor_property="games",
    )

    contexts = [
        summary_result_cache.summary_cache_context(
            session,
            tenant_id=uuid.UUID(int=2),
            project_id=uuid.UUID(int=3),
            branch_id=None,
            property_names=frozenset({"games"}),
            request=request,
            shape_dimensions=dimensions,
        )
        for dimensions in (
            {"cohort_entity_type": "player", "cohort_property_filters": []},
            {"cohort_entity_type": "coach", "cohort_property_filters": []},
            {
                "cohort_entity_type": "player",
                "cohort_property_filters": [{"key": "season", "op": "eq", "values": ["2025-26"]}],
            },
        )
    ]

    assert all(context is not None for context in contexts)
    assert len({context.prefix for context in contexts if context is not None}) == 3


def test_summary_cache_shape_partitions_requested_value_fields(
    monkeypatch, unrestricted_summary_access
) -> None:
    row = {
        "mapping_id": uuid.uuid4(),
        "version": 1,
        "materialization_run_id": uuid.uuid4(),
    }
    result = SimpleNamespace(mappings=lambda: SimpleNamespace(all=lambda: [row]))
    session = SimpleNamespace(execute=lambda *_args, **_kwargs: result)
    monkeypatch.setattr(summary_result_cache, "_has_direct_observations", lambda *a, **k: False)
    monkeypatch.setattr(
        summary_result_cache,
        "active_entity_graph_revision_id",
        lambda *a, **k: uuid.UUID(int=1),
    )
    common = {
        "start": datetime(2025, 1, 1, tzinfo=UTC),
        "end": datetime(2025, 12, 31, tzinfo=UTC),
        "anchor_property": "games",
    }

    first = summary_result_cache.summary_cache_context(
        session,
        tenant_id=uuid.UUID(int=2),
        project_id=uuid.UUID(int=3),
        branch_id=None,
        property_names=frozenset({"games"}),
        request=HistorySummaryRequest(**common, value_fields=["sum"]),
    )
    second = summary_result_cache.summary_cache_context(
        session,
        tenant_id=uuid.UUID(int=2),
        project_id=uuid.UUID(int=3),
        branch_id=None,
        property_names=frozenset({"games"}),
        request=HistorySummaryRequest(**common, value_fields=["mean"]),
    )

    assert first is not None and second is not None
    assert first.prefix != second.prefix
