"""An aborted pipeline transaction rolls back before its governed retry."""

import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from queue import Queue

import pytest
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from backend.core.middleware.principal_context import get_access_principal
from backend.core.transforms.errors import TransformExecutionError
from backend.models.pipelines import ManagedPipelineRunNode
from backend.models.tables.data_tables import DataTable
from backend.modules.managed_pipelines.runs import node_dispatch
from backend.modules.managed_pipelines.runs.streaming import LOCK_WAIT_PHASE
from backend.modules.managed_pipelines.runtime.snapshot_access import require_output_snapshot
from backend.modules.permissions.data_access.record_admission import assert_governed
from backend.tests.integration.operations.test_pipeline_execution_transaction import (
    _produce,
    _run,
)
from backend.tests.integration.operations.test_pipeline_execution_transaction import (
    _remove_pipeline_edges as _remove_pipeline_edges,
)
from backend.tests.integration.operations.test_pipeline_execution_transaction import (
    runtime_sessions as runtime_sessions,
)
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.support.owner_privileges import schema_owner
from backend.workers import managed_pipelines as worker
from backend.workers.pipeline_session import pipeline_execution_session

pytestmark = [pytest.mark.contract, pytest.mark.integration]


def _opposing_writer(owner_engine, first, second, waiting):
    with owner_engine.begin() as connection:
        connection.execute(text("SET LOCAL deadlock_timeout='5s'"))
        connection.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": second})
        waiting.put(connection.scalar(text("SELECT pg_backend_pid()")))
        connection.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": first})


@pytest.mark.parametrize(
    ("restart_transaction", "wrap_error", "committed_inline"),
    [
        (False, None, False),
        (True, None, False),
        (False, "transform", False),
        (True, "sanitized-runtime", False),
        (True, "transform", True),
    ],
    ids=["savepoint", "outer-abort", "wrapped-transform", "sanitized-runtime", "committed-inline"],
)
def test_real_deadlock_preserves_error_rolls_back_and_retries_governed(
    owner_engine,
    access_fixture,
    runtime_sessions,
    monkeypatch,
    restart_transaction,
    wrap_error,
    committed_inline,
):
    if committed_inline:
        from backend.tests.contracts.pipelines.test_pipeline_execution_fence import _transform_run

        run_id = _transform_run(owner_engine, access_fixture, max_attempts=1)
    else:
        run_id = _run(owner_engine, access_fixture)
    first, second = (uuid.uuid4().int % (2**63) for _ in range(2))
    waiting = Queue()
    original_errors, classified_errors = [], []
    retries = []
    opponents = []
    monkeypatch.setattr(worker, "_refresh_settings", lambda: None)
    monkeypatch.setattr(worker, "hold_drain_lease", lambda *a, **k: nullcontext())
    classify = worker.is_lock_contention

    def classify_error(exc):
        classified_errors.append(exc)
        return classify(exc)

    monkeypatch.setattr(worker, "is_lock_contention", classify_error)
    monkeypatch.setattr(
        worker,
        "_retry_contended_advance",
        lambda retry_run, **kwargs: retries.append((retry_run, get_access_principal())),
    )

    with ThreadPoolExecutor(max_workers=1) as pool:

        def lose_lock_race(session, **kwargs):
            if committed_inline:
                node = kwargs["run_node"]
                node.status = "running"
                node.counts = {"phase": "executing", "input_row_count": 5}
                session.add(node)
                session.commit()
            if restart_transaction:
                # A dispatcher can close the node savepoint before a later
                # operation fails. SQLAlchemy still reports an active Session
                # after PostgreSQL has aborted this replacement transaction.
                session.rollback()
            _produce(session, **kwargs)
            # Select the losing participant deterministically without granting
            # any runtime privilege. The test owner sets the timeout, restores
            # the exact prior role, then all dispatch work remains governed.
            with schema_owner(session):
                session.execute(text("SET LOCAL deadlock_timeout='50ms'"))
            assert_governed(session)
            assert get_access_principal() == access_fixture.principal
            pid = session.scalar(text("SELECT pg_backend_pid()"))
            session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": first})
            opponents.append(pool.submit(_opposing_writer, owner_engine, first, second, waiting))
            other_pid = waiting.get(timeout=5)
            with owner_engine.connect() as observer:
                until = time.monotonic() + 5
                while (
                    observer.scalar(
                        text("SELECT :pid=ANY(pg_blocking_pids(:other))"),
                        {"pid": pid, "other": other_pid},
                    )
                    is not True
                ):
                    assert time.monotonic() < until, "opposing writer never waited on the node"
                    time.sleep(0.01)
            try:
                session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": second})
            except OperationalError as exc:
                original_errors.append(exc)
                if wrap_error == "sanitized-runtime":
                    raise RuntimeError("Materialization lineage write was refused") from None
                if wrap_error == "transform":
                    raise TransformExecutionError("transform lost its transaction") from exc
                raise

        monkeypatch.setattr(node_dispatch, "_dispatch_ready_node", lose_lock_race)
        worker.advance_managed_pipeline_run.fn(str(run_id))
        for opponent in opponents:
            opponent.result(timeout=5)

    assert len(original_errors) == len(classified_errors) == 1
    assert original_errors[0].orig.pgcode == "40P01"
    if wrap_error == "sanitized-runtime":
        assert classified_errors[0].__suppress_context__
        assert str(classified_errors[0]) == "Materialization lineage write was refused"
        received = classified_errors[0].__context__
    else:
        received = classified_errors[0].__cause__ if wrap_error else classified_errors[0]
    assert received is original_errors[0]
    assert retries == [(run_id, None)]
    with pipeline_execution_session(run_id) as session:
        assert_governed(session)
        node = session.query(ManagedPipelineRunNode).filter_by(run_id=run_id).one()
        assert node.status == "pending" and node.attempt_count == int(committed_inline)
        if committed_inline:
            assert node.error_samples[-1]["kind"] == "LockContention"
            assert node.error_samples[-1]["previous_counts"] == {
                "phase": "executing",
                "input_row_count": 5,
            }
        assert session.query(DataTable).filter_by(project_id=access_fixture.project).count() == 0

    monkeypatch.setattr(node_dispatch, "_dispatch_ready_node", _produce)
    worker.advance_managed_pipeline_run.fn(str(run_id))
    with pipeline_execution_session(run_id) as session:
        assert_governed(session)
        assert get_access_principal() == access_fixture.principal
        node = session.query(ManagedPipelineRunNode).filter_by(run_id=run_id).one()
        assert node.status == "succeeded" and node.attempt_count == 1 + int(committed_inline)
        receipt = require_output_snapshot(session, node, node.output_assets[0], operation="read")
        assert receipt["sources"][0]["asset_kind"] == "datatable"


def _lock_holder(owner_engine, key, holding, release):
    with owner_engine.begin() as connection:
        connection.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": key})
        holding.put(True)
        release.get(timeout=10)


def test_a_lock_timeout_on_the_last_attempt_retries_instead_of_failing_the_step(
    owner_engine, access_fixture, runtime_sessions, monkeypatch
):
    """A step with no attempts left that waits past lock_timeout on another
    writer's lock (55P03 from a raw query, e.g. the project access lock a
    sibling step's write holds until it commits) is retried once that writer
    commits. It must not fail the run as an unexpected step error, and the
    attempt it never got to use is returned."""
    from backend.tests.contracts.pipelines.test_pipeline_execution_fence import _transform_run

    run_id = _transform_run(owner_engine, access_fixture, max_attempts=1)
    key = uuid.uuid4().int % (2**63)
    holding, release = Queue(), Queue()
    retries = []
    timeouts = []
    monkeypatch.setattr(worker, "_refresh_settings", lambda: None)
    monkeypatch.setattr(worker, "hold_drain_lease", lambda *a, **k: nullcontext())
    monkeypatch.setattr(
        worker,
        "enqueue_managed_pipeline_advance",
        lambda **kwargs: retries.append(kwargs["run_id"]),
    )

    with ThreadPoolExecutor(max_workers=1) as pool:
        holder = pool.submit(_lock_holder, owner_engine, key, holding, release)
        assert holding.get(timeout=5)

        def wait_on_held_lock(session, **kwargs):
            node = kwargs["run_node"]
            node.status = "running"
            node.counts = {"phase": "executing"}
            session.add(node)
            session.commit()
            with schema_owner(session):
                session.execute(text("SET LOCAL lock_timeout='50ms'"))
            try:
                session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": key})
            except OperationalError as exc:
                timeouts.append(exc)
                raise

        monkeypatch.setattr(node_dispatch, "_dispatch_ready_node", wait_on_held_lock)
        worker.advance_managed_pipeline_run.fn(str(run_id))
        release.put(True)
        holder.result(timeout=5)

    assert [exc.orig.pgcode for exc in timeouts] == ["55P03"]
    assert retries == [run_id]
    with pipeline_execution_session(run_id) as session:
        node = session.query(ManagedPipelineRunNode).filter_by(run_id=run_id).one()
        assert (node.status, node.attempt_count) == ("pending", 0)
        assert node.counts["phase"] == LOCK_WAIT_PHASE
        assert session.query(DataTable).filter_by(project_id=access_fixture.project).count() == 0

    monkeypatch.setattr(node_dispatch, "_dispatch_ready_node", _produce)
    worker.advance_managed_pipeline_run.fn(str(run_id))
    with pipeline_execution_session(run_id) as session:
        node = session.query(ManagedPipelineRunNode).filter_by(run_id=run_id).one()
        assert node.status == "succeeded"
