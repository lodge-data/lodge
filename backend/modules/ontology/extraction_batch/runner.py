"""Foundry-style batch extraction runner (server-side worker pool).

The per-document ``entities`` @asset already IS the extraction engine: one
document in, entities + relationships + denials + learned resolution out, with a
projection run for observability. This runner is the ORCHESTRATOR on top: a
worker pool over documents where each worker extracts ONE document by calling
the same code the sensor dispatch calls
(``dispatch_single_asset("entities", partition_key=str(doc_id), metadata=...)``).
Cross-document parallelism lives here; within-document sequencing (the
cross-chunk roster) stays inside the asset.

Resumability + progress live in the ``ontology_extraction_batch_documents``
child table, one row per finished document keyed on ``(batch_id, document_id)``:

- The main loop UPSERTs a child row per completed document with its terminal
  status. That is one O(1) write per document (the old ``processed_document_ids``
  JSONB array rewrote every id on every completion -> O(N^2) over a batch).
- ``pending`` on (re)entry is the resolved scope minus documents whose child row
  is ``succeeded`` or ``skipped``. A ``failed`` (or rate-limited) document has no
  such row, so it is RE-ATTEMPTED on resume instead of being silently dropped.
- The batch's ``succeeded`` / ``failed`` / ``skipped`` counters are recomputed
  from the child rows on each flush, so a document that failed then succeeds on a
  later attempt is counted once (the UPSERT overwrites its child status).

A ``runner_token`` fences the batch to a single live runner. Every runner
generates a fresh token, claims the batch under a row lock (only a ``queued``
batch or a ``running`` batch whose heartbeat went stale is claimable), and gates
every progress write on ``runner_token = :token``. A second runner that takes a
stale batch over rewrites the token; the displaced runner sees the new token at
its next wave (or a rowcount-0 guarded write) and stops, so no two runners ever
double-drain one batch (fixes the create/resume TOCTOU).

``concurrency`` and ``rate_limit_stop`` are LIVE: the per-wave ownership read
also returns the row's ``config``, so an operator PATCHing those knobs mid-run
changes how many documents the next wave keeps in flight (the pool is sized to
``_MAX_CONCURRENCY_CAP`` once and submissions are gated to the live value) and
the breaker threshold, without restarting the batch. Chunk size is deliberately
snapshot-only: in-flight documents already carry their chunking metadata.

Split into submodules by concern: ``runner_config`` (config/state dataclasses +
tunables), ``runner_worker`` (one-document dispatch + outcome classification),
and ``runner_db`` (batch-row claim/ownership + progress persistence). This
module is the facade: it owns the pool-draining orchestration and the public
entrypoint (``run_extraction_batch``).
"""

from __future__ import annotations

import logging
import uuid
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from contextvars import copy_context
from datetime import datetime, timezone
from typing import Iterator

from backend.models.knowledge.ontology_extraction_batches import (
    BATCH_STATUS_CANCELLED,
    BATCH_STATUS_COMPLETED,
    BATCH_STATUS_FAILED,
    BATCH_STATUS_PAUSED,
)
from backend.modules.asset_graph.dispatch.single import dispatch_single_asset
from backend.modules.ontology.extraction_batch.runner_config import (
    _CONSECUTIVE_FAILURE_STOP,
    _MAX_CONCURRENCY_CAP,
    _PROGRESS_FLUSH_SECONDS,
    _SKIP_FRESH_SCOPES,
    DispatchFn,
    SessionFactory,
    _BatchRunConfig,
    _Claim,
    _default_session_factory,
    _DocOutcome,
    _RateState,
)
from backend.modules.ontology.extraction_batch.runner_db import (
    _claim_batch,
    _done_document_ids,
    _flush_progress,
    _read_wave_state,
    _record_documents,
)
from backend.modules.ontology.extraction_batch.runner_worker import (
    _extract_one,
    _is_fresh_succeeded,
)

logger = logging.getLogger(__name__)


def run_extraction_batch(
    batch_id: uuid.UUID,
    *,
    session_factory: SessionFactory | None = None,
    dispatch: DispatchFn | None = None,
    recovery_dispatch_token: uuid.UUID | None = None,
) -> None:
    """Drain a batch's document scope through the worker pool.

    Idempotent and safe to re-enter (create + resume both enqueue this). Fences
    the batch with a fresh ``runner_token``; returns early when the batch is not
    claimable (already terminal, paused, or owned by a fresh runner). A fatal,
    unexpected error stamps the batch ``failed`` (if we still own it) so a crash
    never leaves it stuck ``running``.
    """
    factory: SessionFactory = session_factory or _default_session_factory()
    dispatch_fn: DispatchFn = dispatch or dispatch_single_asset
    token = uuid.uuid4()

    claim = _claim_batch(
        factory,
        batch_id,
        token,
        datetime.now(timezone.utc),
        recovery_dispatch_token,
    )
    if claim is None:
        return

    rate_state = _RateState(base_rate_limit_hits=claim.base_rate_limit_hits)
    try:
        _run_claimed_batch(
            batch_id,
            token=token,
            claim=claim,
            rate_state=rate_state,
            factory=factory,
            dispatch_fn=dispatch_fn,
        )
    except Exception as exc:  # noqa: BLE001 -- a fatal runner error must not wedge the batch
        logger.exception("extraction batch %s drain failed fatally", batch_id)
        # Only stamp failed if we still own the batch; a rowcount-0 write means a
        # fresher runner took over and is responsible for the batch now.
        _flush_progress(
            factory,
            batch_id,
            token,
            now=datetime.now(timezone.utc),
            rate_limit_hits=rate_state.total_rate_limit_hits,
            status=BATCH_STATUS_FAILED,
            mark_completed=True,
            last_error=f"runner error: {exc}"[:500],
        )


def _tenant_over_llm_budget(factory: SessionFactory, tenant_id: uuid.UUID) -> bool:
    """Whether the tenant is at/over its monthly LLM budget (fresh session).

    Runs once per wave, so it opens its own short-lived session rather than
    borrowing a hot one. Fail-open on error: a metering hiccup must not wedge a
    running batch, and the interactive gate still backstops spend.
    """
    from backend.core.ops.token_usage import tenant_over_budget

    try:
        with factory() as session:
            return tenant_over_budget(session, tenant_id)
    except Exception:
        logger.exception("tenant budget check failed for %s; continuing", tenant_id)
        return False


def _run_claimed_batch(
    batch_id: uuid.UUID,
    *,
    token: uuid.UUID,
    claim: _Claim,
    rate_state: _RateState,
    factory: SessionFactory,
    dispatch_fn: DispatchFn,
) -> None:
    """Resolve the scope, compute the pending set from the child table, and drain
    it. Runs under an owned lease (``token``)."""
    from backend.modules.ontology.extraction_batch.scope import resolve_batch_scope

    with factory() as session:
        resolved = resolve_batch_scope(
            session,
            project_id=claim.project_id,
            tenant_id=claim.tenant_id,
            scope_kind=claim.scope_kind,
            document_ids=claim.selected_ids,
        )
        done = _done_document_ids(session, batch_id)

    pending = [doc_id for doc_id in resolved if doc_id not in done]
    total_documents = len(resolved) if claim.first_run else None

    # Stamp the scope size (first run) + heartbeat under the lease. A rowcount-0
    # write means we lost ownership before starting -> stop.
    if not _flush_progress(
        factory,
        batch_id,
        token,
        now=datetime.now(timezone.utc),
        rate_limit_hits=rate_state.total_rate_limit_hits,
        total_documents=total_documents,
    ):
        return

    if not pending:
        _flush_progress(
            factory,
            batch_id,
            token,
            now=datetime.now(timezone.utc),
            rate_limit_hits=rate_state.total_rate_limit_hits,
            status=BATCH_STATUS_COMPLETED,
            mark_completed=True,
        )
        return

    _drain_pool(
        batch_id,
        token=token,
        pending=pending,
        project_id=claim.project_id,
        tenant_id=claim.tenant_id,
        config=claim.config,
        scope_kind=claim.scope_kind,
        rate_state=rate_state,
        factory=factory,
        dispatch_fn=dispatch_fn,
    )


def _drain_pool(
    batch_id: uuid.UUID,
    *,
    token: uuid.UUID,
    pending: list[uuid.UUID],
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    config: _BatchRunConfig,
    scope_kind: str,
    rate_state: _RateState,
    factory: SessionFactory,
    dispatch_fn: DispatchFn,
) -> None:
    """Foundry submission-gated pool: keep the LIVE effective concurrency of
    documents in flight, refill on each completion, and stop promptly on pause /
    cancel / breaker / ownership loss. The batch row's ``config`` rides the same
    per-wave query as status/ownership, so an operator's PATCH to
    ``concurrency`` / ``rate_limit_stop`` takes effect at the next wave without
    restarting the batch. Every completed document is written to the child
    table; batch counters + heartbeat are flushed on a throttle."""
    skip_fresh = scope_kind in _SKIP_FRESH_SCOPES
    queue: Iterator[uuid.UUID] = iter(pending)
    last_flush = datetime.now(timezone.utc)
    # The live throughput knobs; the claim's snapshot seeds the first wave and
    # every later wave refreshes from the row. ``config`` (the claim snapshot)
    # keeps feeding the workers' chunking metadata: chunk size is deliberately
    # not editable mid-run.
    live = config

    def _submit(pool: ThreadPoolExecutor) -> Future[_DocOutcome] | None:
        doc_id = next(queue, None)
        if doc_id is None:
            return None
        return pool.submit(
            copy_context().run,
            _extract_one,
            doc_id,
            project_id=project_id,
            tenant_id=tenant_id,
            config=config,
            batch_id=batch_id,
            skip_fresh=skip_fresh,
            session_factory=factory,
            dispatch=dispatch_fn,
        )

    # The pool is created ONCE at the hard cap; the live concurrency is enforced
    # by gating submissions (in-flight futures never exceed it), so an operator
    # raising or lowering the knob mid-run needs no pool rebuild. The executor
    # spawns threads lazily, so a low-concurrency batch never materializes all
    # cap threads.
    pool = ThreadPoolExecutor(max_workers=_MAX_CONCURRENCY_CAP)
    stopped = False
    try:
        inflight: set[Future[_DocOutcome]] = set()

        def _top_up() -> None:
            # Pool size == cap >= live.concurrency, so every submitted future
            # runs immediately: in-flight futures == documents extracting.
            # Lowering the knob submits nothing until completions bring the
            # in-flight count under the new target; raising it widens the next
            # top-up.
            while len(inflight) < live.concurrency:
                future = _submit(pool)
                if future is None:
                    return
                inflight.add(future)

        _top_up()

        while inflight:
            done, inflight = wait(inflight, return_when=FIRST_COMPLETED)
            outcomes = [future.result() for future in done]
            # Durably record each finished document (child rows) before deciding
            # whether to continue, so a crash mid-drain never loses progress.
            _record_documents(factory, batch_id, tenant_id, outcomes)
            for outcome in outcomes:
                rate_state.record(outcome)

            now = datetime.now(timezone.utc)
            status, owner, live_snapshot = _read_wave_state(factory, batch_id, token)
            if not owner:
                # Row deleted, or a fresher runner took the batch over. Drop our
                # pending work and stop; our writes would no-op anyway.
                stopped = True
                break
            # Honor live config edits (concurrency / rate_limit_stop) from this
            # wave on; ``from_snapshot`` re-clamps, so a raw row edit can never
            # push the effective concurrency past the pool cap.
            live = _BatchRunConfig.from_snapshot(live_snapshot)
            if status == BATCH_STATUS_CANCELLED:
                _flush_progress(
                    factory,
                    batch_id,
                    token,
                    now=now,
                    rate_limit_hits=rate_state.total_rate_limit_hits,
                )
                stopped = True
                break
            if status == BATCH_STATUS_PAUSED:
                _flush_progress(
                    factory,
                    batch_id,
                    token,
                    now=now,
                    rate_limit_hits=rate_state.total_rate_limit_hits,
                )
                stopped = True
                break
            breaker_tripped = (
                live.rate_limit_stop > 0
                and rate_state.consecutive_rate_limits >= live.rate_limit_stop
            )
            if breaker_tripped:
                _flush_progress(
                    factory,
                    batch_id,
                    token,
                    now=now,
                    rate_limit_hits=rate_state.total_rate_limit_hits,
                    status=BATCH_STATUS_PAUSED,
                    last_error=(
                        f"circuit breaker: {rate_state.consecutive_rate_limits} consecutive "
                        f"rate-limit (429) responses reached the configured stop of "
                        f"{live.rate_limit_stop}; paused to avoid hammering the provider"
                    ),
                )
                stopped = True
                break
            if rate_state.consecutive_failures >= _CONSECUTIVE_FAILURE_STOP:
                # Systemic-fault breaker: not rate limits, every document is
                # failing outright (disk full, provider outage, bad creds).
                # Pause instead of burning through the whole scope.
                _flush_progress(
                    factory,
                    batch_id,
                    token,
                    now=now,
                    rate_limit_hits=rate_state.total_rate_limit_hits,
                    status=BATCH_STATUS_PAUSED,
                    last_error=(
                        f"failure breaker: {rate_state.consecutive_failures} consecutive "
                        f"document failures; paused for operator review. Last error: "
                        f"{(rate_state.last_failure_error or 'unknown')[:300]}"
                    ),
                )
                stopped = True
                break
            # Budget breaker: extraction is the dominant background LLM spender,
            # so honor the tenant's monthly budget here the same way the
            # interactive gate does -- pause (don't fail) at the wave boundary so
            # overspend is bounded to the in-flight wave and the operator can
            # resume by raising the budget.
            if tenant_id is not None and _tenant_over_llm_budget(factory, tenant_id):
                _flush_progress(
                    factory,
                    batch_id,
                    token,
                    now=now,
                    rate_limit_hits=rate_state.total_rate_limit_hits,
                    status=BATCH_STATUS_PAUSED,
                    last_error=(
                        "tenant monthly LLM budget exceeded; paused. Raise the "
                        "tenant's budget in Admin -> Tenant Config to resume."
                    ),
                )
                stopped = True
                break

            if (now - last_flush).total_seconds() >= _PROGRESS_FLUSH_SECONDS:
                if not _flush_progress(
                    factory,
                    batch_id,
                    token,
                    now=now,
                    rate_limit_hits=rate_state.total_rate_limit_hits,
                ):
                    stopped = True
                    break
                last_flush = now

            _top_up()
    finally:
        pool.shutdown(wait=True, cancel_futures=True)

    if not stopped:
        _flush_progress(
            factory,
            batch_id,
            token,
            now=datetime.now(timezone.utc),
            rate_limit_hits=rate_state.total_rate_limit_hits,
            status=BATCH_STATUS_COMPLETED,
            mark_completed=True,
        )


__all__ = [
    "run_extraction_batch",
    "_MAX_CONCURRENCY_CAP",
    "_BatchRunConfig",
    "_is_fresh_succeeded",
    "_done_document_ids",
    "_CONSECUTIVE_FAILURE_STOP",
]
