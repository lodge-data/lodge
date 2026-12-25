"""Fan-out beyond the caller's session must be bounded by the pool."""

from __future__ import annotations

import logging
import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from sqlalchemy.pool import NullPool

from backend.core.clients.pool_headroom import (
    UNBOUNDED,
    pool_connection_capacity,
    spare_pool_connections,
)
from backend.modules.ontology.property_values import bulk_writes
from backend.modules.ontology.tabular_mapping.materialization import inserts
from backend.modules.ontology.tabular_mapping.materialization.state import MaterializedRows
from backend.workers import tabular_materialization

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _one_worker_thread(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.config import settings

    monkeypatch.setattr(settings, "worker_threads", 1)


def _engine(*, size: int, max_overflow: int = 0, checkedout: int = 1) -> SimpleNamespace:
    pool = SimpleNamespace(
        size=lambda: size,
        _max_overflow=max_overflow,
        checkedout=lambda: checkedout,
    )
    return SimpleNamespace(pool=pool)


def _session(engine: SimpleNamespace, *, in_transaction: bool = True) -> MagicMock:
    session = MagicMock()
    session.get_bind.return_value = SimpleNamespace(engine=engine)
    session.in_transaction.return_value = in_transaction
    return session


def test_spare_connections_subtract_what_the_pool_already_lent() -> None:
    assert spare_pool_connections(_engine(size=1), caller_holds_connection=True) == 0
    assert spare_pool_connections(_engine(size=4), caller_holds_connection=True) == 3
    assert (
        spare_pool_connections(_engine(size=4, max_overflow=2), caller_holds_connection=True) == 5
    )
    # Other actor threads holding connections shrink the headroom.
    assert spare_pool_connections(_engine(size=4, checkedout=4), caller_holds_connection=True) == 0


def test_pool_capacity_reports_configured_queue_bound() -> None:
    assert pool_connection_capacity(_engine(size=4, max_overflow=2)) == 6
    assert pool_connection_capacity(_engine(size=1, max_overflow=-1)) == UNBOUNDED
    assert pool_connection_capacity(SimpleNamespace(pool=object())) == 0


def test_spare_connections_reserve_one_for_a_caller_without_a_transaction() -> None:
    assert spare_pool_connections(_engine(size=2, checkedout=0), caller_holds_connection=False) == 1
    assert spare_pool_connections(_engine(size=1, checkedout=0), caller_holds_connection=False) == 0


def test_spare_connections_for_pools_without_queue_accounting() -> None:
    assert (
        spare_pool_connections(
            SimpleNamespace(pool=NullPool(lambda: None)), caller_holds_connection=True
        )
        == UNBOUNDED
    )
    assert spare_pool_connections(SimpleNamespace(pool=object()), caller_holds_connection=True) == 0
    unlimited = _engine(size=1, max_overflow=-1)
    assert spare_pool_connections(unlimited, caller_holds_connection=True) == UNBOUNDED - 1


def test_value_insert_shards_collapse_to_the_caller_on_a_one_connection_pool() -> None:
    assert bulk_writes.value_insert_shard_count(_session(_engine(size=1)), requested=4) == 1
    # One spare connection cannot host two shards; do not thread for one.
    assert bulk_writes.value_insert_shard_count(_session(_engine(size=2)), requested=4) == 1


def test_value_insert_shards_are_bounded_by_pool_headroom() -> None:
    assert bulk_writes.value_insert_shard_count(_session(_engine(size=4)), requested=4) == 3
    assert bulk_writes.value_insert_shard_count(_session(_engine(size=8)), requested=4) == 4
    assert bulk_writes.value_insert_shard_count(_session(_engine(size=4)), requested=0) == 1


def test_sibling_threads_each_get_an_even_share_of_the_headroom(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.config import settings

    monkeypatch.setattr(settings, "worker_threads", 2)
    # Pool of 4 shared by two actor threads: 3 spare now, 1 per thread.
    assert bulk_writes.value_insert_shard_count(_session(_engine(size=4)), requested=4) <= 2
    assert bulk_writes.value_insert_shard_count(_session(_engine(size=4)), requested=4) == 1
    assert inserts.bundle_side_write_fits_pool(_session(_engine(size=4))) is True
    # Pool of 8 shared by two threads: each run may add 3 and both still fit.
    assert bulk_writes.value_insert_shard_count(_session(_engine(size=8)), requested=4) == 3
    monkeypatch.setattr(settings, "worker_threads", 1)
    assert bulk_writes.value_insert_shard_count(_session(_engine(size=1)), requested=4) == 1
    assert inserts.bundle_side_write_fits_pool(_session(_engine(size=1))) is False


def test_large_new_entity_batch_runs_sequentially_when_the_pool_is_full(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _session(_engine(size=1))
    lanes: list[tuple[object, int]] = []

    def lane(lane_session, *, tenant_id, project_id, entity_ids):
        lanes.append((lane_session, len(entity_ids)))
        return len(entity_ids)

    monkeypatch.setattr(bulk_writes, "insert_simple_text_values_for_new_entities", lane)
    monkeypatch.setattr(bulk_writes, "insert_strict_number_values_for_new_entities", lane)
    monkeypatch.setattr(
        bulk_writes,
        "_insert_values_for_new_entities_sharded",
        lambda *_args, **_kwargs: pytest.fail("sharded path opened side connections"),
    )
    ids = [uuid.uuid4() for _ in range(bulk_writes._NEW_VALUE_PARALLEL_THRESHOLD)]

    changed = bulk_writes.parallel_insert_values_for_new_entities(
        session,
        tenant_id=None,
        project_id=uuid.uuid4(),
        entity_ids=ids,
        project_branch_id=None,
    )

    assert changed == 2 * len(ids)
    assert lanes == [(session, len(ids)), (session, len(ids))]


def test_large_new_entity_batch_shards_across_spare_connections(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _session(_engine(size=4))
    seen: list[int] = []

    def sharded(_session, *, entity_ids, shard_count, **_kwargs):
        seen.append(shard_count)
        return len(entity_ids)

    monkeypatch.setattr(bulk_writes, "_insert_values_for_new_entities_sharded", sharded)
    monkeypatch.setattr(
        bulk_writes,
        "insert_simple_text_values_for_new_entities",
        lambda *_args, **_kwargs: pytest.fail("sequential lane ran with spare connections"),
    )
    ids = [uuid.uuid4() for _ in range(bulk_writes._NEW_VALUE_PARALLEL_THRESHOLD)]

    changed = bulk_writes.parallel_insert_values_for_new_entities(
        session,
        tenant_id=None,
        project_id=uuid.uuid4(),
        entity_ids=ids,
        project_branch_id=None,
    )

    assert changed == len(ids)
    assert seen == [3]


def _bundle_result() -> MaterializedRows:
    return MaterializedRows(
        pending_tabular_relationship_bundle_values=[{"bundle_id": uuid.uuid4()}]
    )


def test_bundle_side_write_runs_inline_when_the_pool_cannot_lend(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _session(_engine(size=1))
    calls: list[bool] = []
    monkeypatch.setattr(
        inserts,
        "_persist_materialized_row_inserts",
        lambda _session, _result, *, progress_callback, persist_bundles: (
            calls.append(persist_bundles) or {}
        ),
    )

    inserts.persist_materialized_row_inserts(
        session,
        _bundle_result(),
        fenced_side_write=lambda _operation: pytest.fail("side thread needs a connection"),
    )

    assert calls == [True]


def test_bundle_side_write_threads_when_the_pool_has_headroom(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _session(_engine(size=2))
    calls: list[bool] = []
    side_writes: list[object] = []
    monkeypatch.setattr(
        inserts,
        "_persist_materialized_row_inserts",
        lambda _session, _result, *, progress_callback, persist_bundles: (
            calls.append(persist_bundles) or {}
        ),
    )

    inserts.persist_materialized_row_inserts(
        session,
        _bundle_result(),
        fenced_side_write=side_writes.append,
    )

    assert calls == [False]
    assert len(side_writes) == 1


def test_worker_logs_the_headroom_plan_once_per_run(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    from backend.config import settings

    monkeypatch.setattr(settings, "materialization_value_insert_workers", 4)
    run_id = uuid.uuid4()

    with caplog.at_level(logging.INFO, logger=tabular_materialization.__name__):
        tabular_materialization._log_pool_headroom_plan(_session(_engine(size=1)), run_id=run_id)
        tabular_materialization._log_pool_headroom_plan(
            _session(_engine(size=4, max_overflow=2)), run_id=run_id
        )

    messages = [record.getMessage() for record in caplog.records]
    assert messages == [
        f"materialization run {run_id} pool headroom: per_thread_spare=0 "
        "value_insert_shards=1 bundle_side_write=inline",
        f"materialization run {run_id} pool headroom: per_thread_spare=5 "
        "value_insert_shards=4 bundle_side_write=threaded",
    ]
