"""Idempotent-retry proof for the background facet-summary refresh actor.

Registered in ``backend/tests/contracts/architecture/test_worker_rollout_actor_policy_contract.py``
as the proof helper for
``backend/workers/property_facet_summary.py:refresh_property_facet_summary_actor``.
"""

from __future__ import annotations

import uuid
from contextlib import contextmanager

import pytest


def test_actor_retry_after_interruption_recomputes_without_partial_state(monkeypatch):
    """A crash mid-refresh, then a retry, must never leave a partial write.

    ``refresh_project_facet_summary`` is the one that actually enforces
    atomicity (see its own tests); this proves the *actor* wrapper does
    nothing that would defeat that on a retry -- it opens a fresh session
    each call and does not swallow or half-apply a failure.
    """

    import backend.workers.property_facet_summary as worker

    calls: list[str] = []

    @contextmanager
    def fake_session():
        yield object()

    from backend.modules.ontology.property_values.facet_summary import RefreshReport

    def flaky_refresh(_session, project_id, *, pacer):
        calls.append(str(project_id))
        if len(calls) == 1:
            raise RuntimeError("simulated interruption mid-refresh")
        return RefreshReport(refreshed=4)

    monkeypatch.setattr(worker, "_facet_session", fake_session)
    monkeypatch.setattr(
        "backend.modules.ontology.property_values.facet_summary.refresh_project_facet_summary",
        flaky_refresh,
    )

    project_id = uuid.uuid4()

    with pytest.raises(RuntimeError, match="simulated interruption"):
        worker.refresh_property_facet_summary_actor.fn(str(project_id))
    assert calls == [str(project_id)]

    # Retry (what the broker's own retry, or a re-dispatch, does): succeeds
    # and recomputes from scratch rather than resuming half-written state.
    worker.refresh_property_facet_summary_actor.fn(str(project_id))
    assert calls == [str(project_id), str(project_id)]


def test_actor_yields_and_enqueues_one_delayed_continuation(monkeypatch):
    import backend.workers.property_facet_summary as worker

    @contextmanager
    def fake_session():
        yield object()

    class Pacer:
        def after_batch(self, ios, checkpoint):
            checkpoint()

    times = iter([0, worker.PASS_SECONDS])
    queued = []

    def refresh(_session, _project_id, *, pacer):
        pacer.after_batch(1, lambda: None)
        pacer.after_batch(1, lambda: None)
        pytest.fail("the expired pass must not continue")

    monkeypatch.setattr(worker, "monotonic", lambda: next(times))
    monkeypatch.setattr(worker, "_facet_session", fake_session)
    monkeypatch.setattr(
        "backend.modules.ontology.property_values.facet_summary._default_pacer", Pacer
    )
    monkeypatch.setattr(
        "backend.modules.ontology.property_values.facet_summary.refresh_project_facet_summary",
        refresh,
    )
    monkeypatch.setattr(
        worker.refresh_property_facet_summary_actor,
        "send_with_options",
        lambda **options: queued.append(options),
    )

    project_id = uuid.uuid4()
    worker.refresh_property_facet_summary_actor.fn(str(project_id))

    assert queued == [{"args": (str(project_id),), "delay": worker.CONTINUATION_DELAY_MS}]


def test_pacer_yields_while_waiting_for_pressure_to_clear(monkeypatch):
    import backend.workers.property_facet_summary as worker

    class Pacer:
        def after_batch(self, ios, checkpoint):
            checkpoint()
            checkpoint()
            pytest.fail("the expired pass must stop waiting")

    times = iter([1, 2, 5])
    checkpoints = []
    monkeypatch.setattr(worker, "monotonic", lambda: next(times))

    pacer = worker._YieldingPacer(Pacer(), deadline=5)
    pacer.after_batch(1, lambda: checkpoints.append(1))
    assert pacer.expired
    with pytest.raises(worker._PassExpired):
        pacer.after_batch(1, lambda: checkpoints.append(1))

    assert len(checkpoints) == 3


@pytest.mark.parametrize("in_progress", [0, 1])
def test_actor_continues_only_when_the_final_property_remains_unfinished(monkeypatch, in_progress):
    import backend.workers.property_facet_summary as worker
    from backend.modules.ontology.property_values.facet_summary import RefreshReport

    @contextmanager
    def fake_session():
        yield object()

    class Pacer:
        def after_batch(self, ios, checkpoint):
            checkpoint()

    times = iter([0, worker.PASS_SECONDS])
    queued = []

    def refresh(_session, _project_id, *, pacer):
        pacer.after_batch(1, lambda: None)
        return RefreshReport(refreshed=1, in_progress=in_progress)

    monkeypatch.setattr(worker, "monotonic", lambda: next(times))
    monkeypatch.setattr(worker, "_facet_session", fake_session)
    monkeypatch.setattr(
        "backend.modules.ontology.property_values.facet_summary._default_pacer", Pacer
    )
    monkeypatch.setattr(
        "backend.modules.ontology.property_values.facet_summary.refresh_project_facet_summary",
        refresh,
    )
    monkeypatch.setattr(
        worker.refresh_property_facet_summary_actor,
        "send_with_options",
        lambda **options: queued.append(options),
    )
    project_id = uuid.uuid4()

    worker.refresh_property_facet_summary_actor.fn(str(project_id))

    expected = [{"args": (str(project_id),), "delay": worker.CONTINUATION_DELAY_MS}]
    assert queued == (expected if in_progress else [])


def test_actor_continues_when_a_property_yields_before_the_pass_expires(monkeypatch):
    import backend.workers.property_facet_summary as worker
    from backend.modules.ontology.property_values.facet_summary import RefreshReport

    @contextmanager
    def fake_session():
        yield object()

    queued = []
    monkeypatch.setattr(worker, "_facet_session", fake_session)
    monkeypatch.setattr(
        "backend.modules.ontology.property_values.facet_summary.refresh_project_facet_summary",
        lambda *_args, **_kwargs: RefreshReport(in_progress=1),
    )
    monkeypatch.setattr(
        worker.refresh_property_facet_summary_actor,
        "send_with_options",
        lambda **options: queued.append(options),
    )
    project_id = uuid.uuid4()
    worker.refresh_property_facet_summary_actor.fn(str(project_id))
    assert queued == [{"args": (str(project_id),), "delay": worker.CONTINUATION_DELAY_MS}]


def test_failed_continuation_is_not_silently_lost(monkeypatch):
    import backend.workers.property_facet_summary as worker

    @contextmanager
    def fake_session():
        yield object()

    def expired(*args, **kwargs):
        raise worker._PassExpired

    def broker_failed(**kwargs):
        raise RuntimeError("broker unavailable")

    monkeypatch.setattr(worker, "_facet_session", fake_session)
    monkeypatch.setattr(
        "backend.modules.ontology.property_values.facet_summary.refresh_project_facet_summary",
        expired,
    )
    monkeypatch.setattr(
        worker.refresh_property_facet_summary_actor, "send_with_options", broker_failed
    )

    with pytest.raises(RuntimeError, match="broker unavailable"):
        worker.refresh_property_facet_summary_actor.fn(str(uuid.uuid4()))


def test_dispatch_never_raises_when_the_broker_is_unavailable(monkeypatch):
    """A dispatch failure must never fail the property-index run that triggered it."""

    import backend.workers.property_facet_summary as worker

    def boom(_project_id):
        raise RuntimeError("broker unreachable")

    monkeypatch.setattr(worker.refresh_property_facet_summary_actor, "send", boom)

    worker.dispatch_property_facet_summary_refresh(project_id=uuid.uuid4())
