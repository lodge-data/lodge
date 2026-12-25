"""Runner tests: counters, resumability, pause/cancel honoring, circuit breaker.

The runner is exercised with a fake ``dispatch`` that records every document it
was asked to extract and returns a scripted per-document outcome. Real
``dispatch_single_asset`` is never called, so no LLM / asset-graph machinery
runs; the tests assert purely on the batch's persisted progress.
"""

from __future__ import annotations

import threading
import uuid
from datetime import timedelta

from backend.models.knowledge.ontology_extraction_batches import (
    BATCH_STATUS_CANCELLED,
    BATCH_STATUS_COMPLETED,
    BATCH_STATUS_PAUSED,
    BATCH_STATUS_RUNNING,
    SCOPE_KIND_ALL,
    SCOPE_KIND_SELECTED,
)
from backend.modules.asset_graph.runtime.runner import (
    AssetRunResult,
    MaterializationRunResult,
    RunStatus,
)
from backend.modules.ontology.extraction_batch.runner import run_extraction_batch
from backend.tests.unit.extraction_batch.conftest import CommittedWorld, utcnow


def _success() -> MaterializationRunResult:
    return MaterializationRunResult(
        per_asset=(AssetRunResult(key="entities", status=RunStatus.SUCCESS),)
    )


def _failure(error: str = "boom") -> MaterializationRunResult:
    return MaterializationRunResult(
        per_asset=(AssetRunResult(key="entities", status=RunStatus.FAILED, error=error),)
    )


class _RecordingDispatch:
    """A fake ``dispatch`` that records calls and returns scripted outcomes."""

    def __init__(self, outcomes: dict[str, MaterializationRunResult] | None = None) -> None:
        self.outcomes = outcomes or {}
        self.default = _success()
        self.calls: list[str] = []
        self._lock = threading.Lock()

    def __call__(self, session, asset_key, *, partition_key, include_upstream, metadata):
        with self._lock:
            self.calls.append(partition_key)
        assert asset_key == "entities"
        assert include_upstream is False
        assert "max_chunk_tokens" in metadata
        assert "batch_id" in metadata
        return self.outcomes.get(partition_key, self.default)


def test_counts_success_and_failure_to_completion(world: CommittedWorld) -> None:
    docs = [world.add_document() for _ in range(5)]
    succeed, succeed2, succeed3, fail, fail2 = docs
    dispatch = _RecordingDispatch(
        {
            str(fail): _failure(),
            str(fail2): _failure(),
        }
    )
    batch_id = world.create_batch(scope_kind=SCOPE_KIND_SELECTED, document_ids=docs)

    run_extraction_batch(batch_id, session_factory=world.factory, dispatch=dispatch)

    batch = world.get_batch(batch_id)
    assert batch.status == BATCH_STATUS_COMPLETED
    assert batch.succeeded == 3
    assert batch.failed == 2
    assert batch.skipped == 0
    assert batch.total_documents == 5
    assert sorted(dispatch.calls) == sorted(str(d) for d in docs)
    assert batch.completed_at is not None
    assert batch.started_at is not None

    # The child-table ledger records one row per finished document with its
    # terminal status.
    ledger = world.batch_document_statuses(batch_id)
    assert ledger == {
        succeed: "succeeded",
        succeed2: "succeeded",
        succeed3: "succeeded",
        fail: "failed",
        fail2: "failed",
    }
    # KEY INVERSION vs the old array model: a FAILED document is NOT recorded as
    # done, so a subsequent resume RE-ATTEMPTS it (the two successes stay done).
    assert world.pending_after_resume(batch_id) == {fail, fail2}


def test_failed_document_succeeds_and_is_counted_once_on_resume(
    world: CommittedWorld,
) -> None:
    docs = [world.add_document() for _ in range(3)]
    ok, flaky, ok2 = docs
    # First run: the flaky document fails.
    dispatch = _RecordingDispatch({str(flaky): _failure("boom")})
    batch_id = world.create_batch(scope_kind=SCOPE_KIND_SELECTED, document_ids=docs)
    run_extraction_batch(batch_id, session_factory=world.factory, dispatch=dispatch)

    batch = world.get_batch(batch_id)
    assert batch.succeeded == 2
    assert batch.failed == 1
    assert world.pending_after_resume(batch_id) == {flaky}

    # Resume: only the failed document is re-attempted, and this time succeeds.
    world.set_status(batch_id, "queued")
    resume_dispatch = _RecordingDispatch()
    run_extraction_batch(batch_id, session_factory=world.factory, dispatch=resume_dispatch)

    assert resume_dispatch.calls == [str(flaky)]
    resumed = world.get_batch(batch_id)
    assert resumed.status == BATCH_STATUS_COMPLETED
    # Counted once: the UPSERT overwrote the failed ledger row with succeeded.
    assert resumed.succeeded == 3
    assert resumed.failed == 0
    assert resumed.total_documents == 3
    assert world.pending_after_resume(batch_id) == set()


def test_resume_skips_already_processed_documents(world: CommittedWorld) -> None:
    docs = [world.add_document() for _ in range(5)]
    already = docs[:2]
    remaining = docs[2:]
    dispatch = _RecordingDispatch()
    # A resumed batch: two documents already processed + counted, started earlier.
    batch_id = world.create_batch(
        scope_kind=SCOPE_KIND_SELECTED,
        document_ids=docs,
        processed=already,
        succeeded=2,
        total_documents=5,
        started_at=utcnow(),
    )

    run_extraction_batch(batch_id, session_factory=world.factory, dispatch=dispatch)

    batch = world.get_batch(batch_id)
    assert batch.status == BATCH_STATUS_COMPLETED
    # The already-processed docs were never re-dispatched.
    assert sorted(dispatch.calls) == sorted(str(d) for d in remaining)
    assert batch.succeeded == 5
    assert batch.total_documents == 5
    assert set(world.batch_document_statuses(batch_id)) == set(docs)


def test_selected_scope_reextracts_fresh_documents(world: CommittedWorld) -> None:
    fresh_doc = world.add_document(updated_at=utcnow())
    # A succeeded execution finished after the document's updated_at makes it
    # "fresh". For scope=selected the operator explicitly chose the document, so
    # it is force-re-extracted (B6) rather than skipped.
    world.add_succeeded_execution(fresh_doc, last_finished_at=utcnow())
    other_doc = world.add_document(updated_at=utcnow())
    dispatch = _RecordingDispatch()
    batch_id = world.create_batch(
        scope_kind=SCOPE_KIND_SELECTED, document_ids=[fresh_doc, other_doc]
    )

    run_extraction_batch(batch_id, session_factory=world.factory, dispatch=dispatch)

    batch = world.get_batch(batch_id)
    assert batch.status == BATCH_STATUS_COMPLETED
    assert sorted(dispatch.calls) == sorted([str(fresh_doc), str(other_doc)])
    assert batch.skipped == 0
    assert batch.succeeded == 2


def test_is_fresh_succeeded_predicate(world: CommittedWorld) -> None:
    """The stale/never_run resume-race skip guard: a document is fresh only when
    a succeeded ``entities`` run finished at/after the document's updated_at."""
    from backend.modules.ontology.extraction_batch.runner import _is_fresh_succeeded

    base = utcnow()
    fresh = world.add_document(updated_at=base)
    world.add_succeeded_execution(fresh, last_finished_at=base + timedelta(hours=1))
    stale = world.add_document(updated_at=base + timedelta(hours=2))
    world.add_succeeded_execution(stale, last_finished_at=base + timedelta(hours=1))
    never = world.add_document(updated_at=base)

    with world.session() as session:
        assert _is_fresh_succeeded(
            session, document_id=fresh, project_id=world.project_id, tenant_id=world.tenant_id
        )
        assert not _is_fresh_succeeded(
            session, document_id=stale, project_id=world.project_id, tenant_id=world.tenant_id
        )
        assert not _is_fresh_succeeded(
            session, document_id=never, project_id=world.project_id, tenant_id=world.tenant_id
        )


def test_all_scope_does_not_skip_fresh_documents(world: CommittedWorld) -> None:
    fresh_doc = world.add_document(updated_at=utcnow())
    world.add_succeeded_execution(fresh_doc, last_finished_at=utcnow())
    dispatch = _RecordingDispatch()
    batch_id = world.create_batch(scope_kind=SCOPE_KIND_ALL)

    run_extraction_batch(batch_id, session_factory=world.factory, dispatch=dispatch)

    batch = world.get_batch(batch_id)
    assert batch.status == BATCH_STATUS_COMPLETED
    # scope=all forces a full re-extract, so the fresh doc IS dispatched.
    assert dispatch.calls == [str(fresh_doc)]
    assert batch.skipped == 0
    assert batch.succeeded == 1


def test_pause_mid_run_is_honored(world: CommittedWorld) -> None:
    docs = [world.add_document() for _ in range(12)]
    batch_id = world.create_batch(
        scope_kind=SCOPE_KIND_SELECTED,
        document_ids=docs,
        config={"concurrency": 1},
    )

    class _PausingDispatch(_RecordingDispatch):
        def __call__(self, session, asset_key, *, partition_key, include_upstream, metadata):
            result = super().__call__(
                session,
                asset_key,
                partition_key=partition_key,
                include_upstream=include_upstream,
                metadata=metadata,
            )
            if len(self.calls) == 3:
                world.set_status(batch_id, BATCH_STATUS_PAUSED)
            return result

    dispatch = _PausingDispatch()
    run_extraction_batch(batch_id, session_factory=world.factory, dispatch=dispatch)

    batch = world.get_batch(batch_id)
    assert batch.status == BATCH_STATUS_PAUSED
    # The pool stopped submitting new work, so not every document ran.
    assert len(dispatch.calls) < len(docs)
    assert len(world.batch_document_statuses(batch_id)) < len(docs)


def test_cancel_mid_run_is_honored(world: CommittedWorld) -> None:
    docs = [world.add_document() for _ in range(12)]
    batch_id = world.create_batch(
        scope_kind=SCOPE_KIND_SELECTED,
        document_ids=docs,
        config={"concurrency": 1},
    )

    class _CancellingDispatch(_RecordingDispatch):
        def __call__(self, session, asset_key, *, partition_key, include_upstream, metadata):
            result = super().__call__(
                session,
                asset_key,
                partition_key=partition_key,
                include_upstream=include_upstream,
                metadata=metadata,
            )
            if len(self.calls) == 3:
                world.set_status(batch_id, BATCH_STATUS_CANCELLED)
            return result

    dispatch = _CancellingDispatch()
    run_extraction_batch(batch_id, session_factory=world.factory, dispatch=dispatch)

    batch = world.get_batch(batch_id)
    assert batch.status == BATCH_STATUS_CANCELLED
    assert len(dispatch.calls) < len(docs)


def test_circuit_breaker_pauses_on_consecutive_rate_limits(world: CommittedWorld) -> None:
    docs = [world.add_document() for _ in range(20)]
    rate_limited = _failure("Error 429: Too Many Requests")
    dispatch = _RecordingDispatch({str(d): rate_limited for d in docs})
    batch_id = world.create_batch(
        scope_kind=SCOPE_KIND_SELECTED,
        document_ids=docs,
        config={"concurrency": 1, "rate_limit_stop": 3},
    )

    run_extraction_batch(batch_id, session_factory=world.factory, dispatch=dispatch)

    batch = world.get_batch(batch_id)
    assert batch.status == BATCH_STATUS_PAUSED
    assert batch.rate_limit_hits >= 3
    assert batch.last_error is not None
    assert "circuit breaker" in batch.last_error
    # The breaker stopped the run early rather than draining all 20 docs.
    assert len(dispatch.calls) < len(docs)


def test_live_concurrency_increase_widens_inflight_mid_drain(
    world: CommittedWorld,
) -> None:
    """An operator PATCHing concurrency mid-run takes effect at the next wave:
    the pool goes from one in-flight document to ``target`` genuinely concurrent
    dispatches without restarting the batch."""
    docs = [world.add_document() for _ in range(12)]
    batch_id = world.create_batch(
        scope_kind=SCOPE_KIND_SELECTED,
        document_ids=docs,
        config={"concurrency": 1, "rate_limit_stop": 0},
    )
    target = 3

    class _ConcurrencyProbe(_RecordingDispatch):
        """Tracks how many dispatch calls overlap in time. The first call bumps
        the config row; later calls rendezvous until ``target`` of them are
        active at once (with a timeout escape so a regression fails the final
        assert instead of hanging the suite)."""

        def __init__(self) -> None:
            super().__init__()
            self.active = 0
            self.max_active = 0
            self.condition = threading.Condition()
            self.saturated = threading.Event()
            self.gave_up = threading.Event()

        def _released(self) -> bool:
            return self.saturated.is_set() or self.gave_up.is_set()

        def __call__(self, session, asset_key, *, partition_key, include_upstream, metadata):
            result = super().__call__(
                session,
                asset_key,
                partition_key=partition_key,
                include_upstream=include_upstream,
                metadata=metadata,
            )
            with self._lock:
                first_call = len(self.calls) == 1
            if first_call:
                # concurrency=1 guarantees this call is alone in flight; the
                # "operator" raises the knob while the batch is draining.
                world.set_config(batch_id, {"concurrency": target, "rate_limit_stop": 0})
                return result
            with self.condition:
                self.active += 1
                self.max_active = max(self.max_active, self.active)
                if self.active >= target:
                    self.saturated.set()
                self.condition.notify_all()
                if not self.condition.wait_for(self._released, timeout=10):
                    self.gave_up.set()
                    self.condition.notify_all()
                self.active -= 1
            return result

    dispatch = _ConcurrencyProbe()
    run_extraction_batch(batch_id, session_factory=world.factory, dispatch=dispatch)

    # The wave after the config change topped the pool up to the new target and
    # those documents ran concurrently. In-flight futures are gated at the live
    # concurrency, so the probe can never exceed the target either.
    assert dispatch.saturated.is_set()
    assert dispatch.max_active == target
    batch = world.get_batch(batch_id)
    assert batch.status == BATCH_STATUS_COMPLETED
    assert batch.succeeded == len(docs)


def test_live_rate_limit_stop_enable_mid_drain_trips_breaker(
    world: CommittedWorld,
) -> None:
    """The breaker threshold is re-read each wave: a batch created with the
    breaker OFF pauses once an operator sets a stop mid-run."""
    docs = [world.add_document() for _ in range(20)]
    batch_id = world.create_batch(
        scope_kind=SCOPE_KIND_SELECTED,
        document_ids=docs,
        config={"concurrency": 1, "rate_limit_stop": 0},
    )

    class _EnablingDispatch(_RecordingDispatch):
        def __call__(self, session, asset_key, *, partition_key, include_upstream, metadata):
            super().__call__(
                session,
                asset_key,
                partition_key=partition_key,
                include_upstream=include_upstream,
                metadata=metadata,
            )
            if len(self.calls) == 2:
                world.set_config(batch_id, {"concurrency": 1, "rate_limit_stop": 3})
            return _failure("Error 429: Too Many Requests")

    dispatch = _EnablingDispatch()
    run_extraction_batch(batch_id, session_factory=world.factory, dispatch=dispatch)

    batch = world.get_batch(batch_id)
    assert batch.status == BATCH_STATUS_PAUSED
    assert batch.last_error is not None
    assert "circuit breaker" in batch.last_error
    assert batch.rate_limit_hits >= 3
    # With the created (breaker-off) config the runner would have drained all
    # 20 documents; the live edit stopped it early.
    assert len(dispatch.calls) < len(docs)


def test_live_rate_limit_stop_disable_mid_drain_keeps_draining(
    world: CommittedWorld,
) -> None:
    """The inverse edit: raising the stop to 0 (off) mid-run prevents the pause
    the created config would have forced."""
    docs = [world.add_document() for _ in range(8)]
    rate_limited = _failure("Error 429: Too Many Requests")
    batch_id = world.create_batch(
        scope_kind=SCOPE_KIND_SELECTED,
        document_ids=docs,
        config={"concurrency": 1, "rate_limit_stop": 3},
    )

    class _DisablingDispatch(_RecordingDispatch):
        def __call__(self, session, asset_key, *, partition_key, include_upstream, metadata):
            super().__call__(
                session,
                asset_key,
                partition_key=partition_key,
                include_upstream=include_upstream,
                metadata=metadata,
            )
            if len(self.calls) == 1:
                world.set_config(batch_id, {"concurrency": 1, "rate_limit_stop": 0})
            return rate_limited

    dispatch = _DisablingDispatch()
    run_extraction_batch(batch_id, session_factory=world.factory, dispatch=dispatch)

    batch = world.get_batch(batch_id)
    # Never paused: every document was attempted despite 8 consecutive 429s,
    # because the live threshold read as 0 (off) from the first wave on.
    assert batch.status == BATCH_STATUS_COMPLETED
    assert batch.failed == len(docs)
    assert batch.rate_limit_hits == len(docs)
    assert len(dispatch.calls) == len(docs)


def test_config_snapshot_clamps_concurrency_to_cap() -> None:
    """The runner-side clamp: a raw row edit (or drifted setting) can never push
    the effective concurrency past the pool cap or below one worker."""
    from backend.modules.ontology.extraction_batch.runner import (
        _MAX_CONCURRENCY_CAP,
        _BatchRunConfig,
    )

    assert _BatchRunConfig.from_snapshot({"concurrency": 999}).concurrency == _MAX_CONCURRENCY_CAP
    assert _BatchRunConfig.from_snapshot({"concurrency": -5}).concurrency == 1
    assert (
        _BatchRunConfig.from_snapshot({"concurrency": _MAX_CONCURRENCY_CAP}).concurrency
        == _MAX_CONCURRENCY_CAP
    )


def test_terminal_batch_is_not_rerun(world: CommittedWorld) -> None:
    docs = [world.add_document() for _ in range(3)]
    dispatch = _RecordingDispatch()
    batch_id = world.create_batch(
        scope_kind=SCOPE_KIND_SELECTED,
        document_ids=docs,
        status=BATCH_STATUS_COMPLETED,
    )

    run_extraction_batch(batch_id, session_factory=world.factory, dispatch=dispatch)

    assert dispatch.calls == []


def test_running_batch_with_fresh_heartbeat_is_not_double_run(
    world: CommittedWorld,
) -> None:
    docs = [world.add_document() for _ in range(3)]
    # A live runner already owns this batch (fresh heartbeat + its own token).
    batch_id = world.create_batch(
        scope_kind=SCOPE_KIND_SELECTED,
        document_ids=docs,
        status=BATCH_STATUS_RUNNING,
        started_at=utcnow(),
        heartbeat_at=utcnow(),
        runner_token=uuid.uuid4(),
    )
    dispatch = _RecordingDispatch()

    run_extraction_batch(batch_id, session_factory=world.factory, dispatch=dispatch)

    # The second runner did not claim the batch, so nothing was dispatched.
    assert dispatch.calls == []


def test_running_batch_with_stale_heartbeat_is_reclaimed(world: CommittedWorld) -> None:
    docs = [world.add_document() for _ in range(3)]
    # A crashed runner: status running but the heartbeat is far in the past.
    batch_id = world.create_batch(
        scope_kind=SCOPE_KIND_SELECTED,
        document_ids=docs,
        status=BATCH_STATUS_RUNNING,
        started_at=utcnow() - timedelta(hours=1),
        heartbeat_at=utcnow() - timedelta(hours=1),
        runner_token=uuid.uuid4(),
    )
    dispatch = _RecordingDispatch()

    run_extraction_batch(batch_id, session_factory=world.factory, dispatch=dispatch)

    batch = world.get_batch(batch_id)
    assert batch.status == BATCH_STATUS_COMPLETED
    assert sorted(dispatch.calls) == sorted(str(d) for d in docs)


def test_ownership_loss_mid_drain_stops_the_displaced_runner(
    world: CommittedWorld,
) -> None:
    docs = [world.add_document() for _ in range(12)]
    batch_id = world.create_batch(
        scope_kind=SCOPE_KIND_SELECTED,
        document_ids=docs,
        config={"concurrency": 1},
    )

    class _TakeoverDispatch(_RecordingDispatch):
        def __call__(self, session, asset_key, *, partition_key, include_upstream, metadata):
            result = super().__call__(
                session,
                asset_key,
                partition_key=partition_key,
                include_upstream=include_upstream,
                metadata=metadata,
            )
            # A fresher runner takes the batch over: rewrite runner_token.
            if len(self.calls) == 2:
                with world.session() as s:
                    from sqlalchemy import text

                    s.execute(
                        text(
                            "UPDATE ontology_extraction_batches "
                            "SET runner_token = :t WHERE id = :id"
                        ),
                        {"t": uuid.uuid4(), "id": batch_id},
                    )
                    s.commit()
            return result

    dispatch = _TakeoverDispatch()
    run_extraction_batch(batch_id, session_factory=world.factory, dispatch=dispatch)

    # The displaced runner observed the new token and stopped submitting work
    # rather than draining all 12 documents.
    assert len(dispatch.calls) < len(docs)


def test_empty_scope_completes_immediately(world: CommittedWorld) -> None:
    dispatch = _RecordingDispatch()
    batch_id = world.create_batch(scope_kind=SCOPE_KIND_ALL)

    run_extraction_batch(batch_id, session_factory=world.factory, dispatch=dispatch)

    batch = world.get_batch(batch_id)
    assert batch.status == BATCH_STATUS_COMPLETED
    assert batch.total_documents == 0
    assert dispatch.calls == []


def test_worker_exception_is_isolated_as_failure(world: CommittedWorld) -> None:
    docs = [world.add_document() for _ in range(3)]
    bad = docs[1]

    class _ExplodingDispatch(_RecordingDispatch):
        def __call__(self, session, asset_key, *, partition_key, include_upstream, metadata):
            super().__call__(
                session,
                asset_key,
                partition_key=partition_key,
                include_upstream=include_upstream,
                metadata=metadata,
            )
            if partition_key == str(bad):
                raise RuntimeError("dispatch blew up")
            return _success()

    dispatch = _ExplodingDispatch()
    batch_id = world.create_batch(scope_kind=SCOPE_KIND_SELECTED, document_ids=docs)

    run_extraction_batch(batch_id, session_factory=world.factory, dispatch=dispatch)

    batch = world.get_batch(batch_id)
    assert batch.status == BATCH_STATUS_COMPLETED
    assert batch.succeeded == 2
    assert batch.failed == 1
    # The exploding document is recorded failed (isolated), not lost.
    assert world.batch_document_statuses(batch_id)[bad] == "failed"


def test_consecutive_failure_breaker_pauses_batch(world: CommittedWorld) -> None:
    """A systemic fault (every document failing outright, NOT rate limits) must
    pause the batch instead of burning through the whole scope. Regression: a
    full disk could fail every dispatch while the batch
    reported success."""

    from backend.modules.ontology.extraction_batch import runner as runner_module

    docs = [world.add_document() for _ in range(20)]
    dispatch = _RecordingDispatch(
        {str(doc): _failure("FileNotFoundError: no space left") for doc in docs}
    )
    batch_id = world.create_batch(scope_kind=SCOPE_KIND_SELECTED, document_ids=docs)

    run_extraction_batch(batch_id, session_factory=world.factory, dispatch=dispatch)

    batch = world.get_batch(batch_id)
    assert batch.status == BATCH_STATUS_PAUSED
    assert "failure breaker" in (batch.last_error or "")
    assert "FileNotFoundError" in (batch.last_error or "")
    # It stopped near the threshold, far short of the full scope.
    assert len(dispatch.calls) < len(docs)
    assert len(dispatch.calls) >= runner_module._CONSECUTIVE_FAILURE_STOP
    # Every failed document remains retryable on resume.
    assert world.pending_after_resume(batch_id) == set(docs)


def test_success_resets_consecutive_failure_count(world: CommittedWorld) -> None:
    """Interleaved successes keep the failure breaker from tripping."""

    docs = [world.add_document() for _ in range(20)]
    # Alternate failure/success so no consecutive streak forms.
    outcomes = {}
    for i, doc in enumerate(docs):
        if i % 2 == 0:
            outcomes[str(doc)] = _failure("intermittent")
    dispatch = _RecordingDispatch(outcomes)
    batch_id = world.create_batch(scope_kind=SCOPE_KIND_SELECTED, document_ids=docs)

    run_extraction_batch(batch_id, session_factory=world.factory, dispatch=dispatch)

    batch = world.get_batch(batch_id)
    assert batch.status == BATCH_STATUS_COMPLETED
    assert batch.failed == 10
    assert batch.succeeded == 10
