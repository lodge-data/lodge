"""Configured M3 waits out a scale-to-zero cold start and stays inside its worker's SQL pool."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlmodel import Session

from backend.config import settings
from backend.modules.modeling import inference
from backend.modules.modeling.errors import ModelInferenceError
from backend.modules.ontology.identity_resolution.candidates import (
    governed_scoring,
    model_cold_start,
)
from backend.modules.ontology.identity_resolution.outcomes import DISTINCT
from backend.modules.ontology.identity_resolution.types import (
    AdjudicatorFailedError,
    ResolutionRunCancelled,
)
from backend.tests.unit.misc.test_governed_scoring_backpressure import _Clock
from backend.tests.unit.misc.test_governed_scoring_backpressure import governed as governed

_PREDICTION = {"outcome": DISTINCT, "confidence": 0.99}


def _unavailable() -> ModelInferenceError:
    return ModelInferenceError(
        inference.MODEL_APP_UNAVAILABLE,
        "Azure live inference failed with HTTP 503",
        status_code=503,
    )


@pytest.fixture
def cold(governed, monkeypatch):
    """Scripted executions behind fresh admissions, and a scripted health probe."""

    clock = _Clock()
    executions: list[Exception | None] = []
    health: list[dict | None] = []
    probes: list[str] = []
    progress = SimpleNamespace(started=[], cleared=[])

    def admit(*_args, **kwargs):
        governed.keys.append(kwargs["idempotency_key"])
        return SimpleNamespace(replay=None, request_id=uuid.uuid4())

    def execute(_request_id):
        outcome = executions.pop(0) if executions else None
        if outcome is not None:
            raise outcome
        return SimpleNamespace(
            predictions=[_PREDICTION],
            telemetry={"governed_pair_schema": "identity_evidence_v1"},
        )

    def probe(fqdn, **_kwargs):
        probes.append(fqdn)
        return health.pop(0) if health else {"status": "ready"}

    monkeypatch.setattr(governed_scoring.inference, "admit_inference", admit)
    monkeypatch.setattr(governed_scoring.inference, "execute_inference", execute)
    monkeypatch.setattr(model_cold_start, "time", clock)
    monkeypatch.setattr(model_cold_start, "probe_model_health", probe)

    run_progress = SimpleNamespace(
        operation_start=lambda operation, **kwargs: progress.started.append(
            (operation, kwargs["label"])
        ),
        operation_clear=lambda: progress.cleared.append(1),
    )

    def build_with_progress(on_wait=None):
        return governed_scoring.configured_model_batch_scorer(
            object(),
            contract=governed.contract,
            model_identity="m3-test",
            on_wait=on_wait if on_wait is not None else (lambda: governed.waits.append(1)),
            progress=run_progress,
        )

    return SimpleNamespace(
        build=build_with_progress,
        clock=clock,
        executions=executions,
        health=health,
        probes=probes,
        progress=progress,
        keys=governed.keys,
        waits=governed.waits,
    )


def test_a_cold_app_is_waited_for_and_the_batch_runs_again_under_a_new_key(cold):
    cold.executions.append(_unavailable())
    cold.health.extend([None, None, {"status": "loading"}, {"status": "ready"}])

    assert cold.build()([["Acme", "Acme Inc"]]) == [_PREDICTION]

    assert cold.probes == ["m3.example.azurecontainerapps.io"] * 4
    interval = model_cold_start.COLD_START_PROBE_INTERVAL_SECONDS
    assert cold.clock.sleeps == [interval] * 3
    # Once on entry, then before each sleep.
    assert len(cold.waits) == 4
    assert cold.progress.started == [("model_cold_start", "Starting M3")]
    assert cold.progress.cleared == [1]
    # The failed request keeps its key; the retry is a new request.
    assert len(cold.keys) == 2
    assert cold.keys[1] == f"{cold.keys[0]}:attempt-2"


def test_an_app_that_never_becomes_ready_holds_the_run_within_the_budget(cold):
    cold.executions.append(_unavailable())
    cold.health.extend([None] * 10_000)

    with pytest.raises(AdjudicatorFailedError, match="did not become ready.*holding the run"):
        cold.build()([["Acme", "Acme Inc"]])

    assert sum(cold.clock.sleeps) <= model_cold_start.COLD_START_WAIT_SECONDS
    assert sum(cold.clock.sleeps) >= model_cold_start.COLD_START_WAIT_SECONDS - (
        2 * model_cold_start.COLD_START_PROBE_INTERVAL_SECONDS
    )
    assert len(cold.keys) == 1


def test_a_ready_app_that_keeps_failing_holds_after_the_attempt_limit(cold):
    cold.executions.extend([_unavailable()] * model_cold_start.COLD_START_ATTEMPTS)

    with pytest.raises(ModelInferenceError) as failed:
        cold.build()([["Acme", "Acme Inc"]])

    assert failed.value.code == inference.MODEL_APP_UNAVAILABLE
    assert len(cold.keys) == model_cold_start.COLD_START_ATTEMPTS
    assert len(set(cold.keys)) == model_cold_start.COLD_START_ATTEMPTS
    assert cold.clock.sleeps == []


@pytest.mark.parametrize(
    "error",
    [
        ModelInferenceError("azure_inference_failed", "HTTP 500", status_code=502),
        ModelInferenceError("inference_response_invalid", "mismatch", status_code=502),
        ModelInferenceError("inference_policy_unavailable", "policy", status_code=409),
    ],
)
def test_other_inference_failures_hold_at_once_without_probing(cold, error):
    cold.executions.append(error)

    with pytest.raises(ModelInferenceError) as failed:
        cold.build()([["Acme", "Acme Inc"]])

    assert failed.value is error
    assert cold.probes == [] and cold.clock.sleeps == []
    assert len(cold.keys) == 1


def _cancelled():
    raise ResolutionRunCancelled("cancelled by an operator")


def test_a_cancel_while_the_app_starts_stops_the_run(cold):
    cold.executions.append(_unavailable())
    cold.health.extend([None] * 5)
    checks = iter([None])

    def cancel_after_the_first_check():
        if next(checks, "cancel") == "cancel":
            _cancelled()

    with pytest.raises(ResolutionRunCancelled):
        cold.build(on_wait=cancel_after_the_first_check)([["Acme", "Acme Inc"]])

    assert cold.probes == ["m3.example.azurecontainerapps.io"]
    assert cold.clock.sleeps == []


def test_a_cancel_stops_the_retry_when_the_app_is_already_warm(cold):
    """A warm app answers its first probe, so the gate never sleeps."""
    cold.executions.append(_unavailable())

    with pytest.raises(ResolutionRunCancelled):
        cold.build(on_wait=_cancelled)([["Acme", "Acme Inc"]])

    assert len(cold.keys) == 1
    assert cold.probes == []


def _engine(pool_size: int):
    return create_engine(
        "postgresql+psycopg2://lodge@127.0.0.1:1/unused", pool_size=pool_size, max_overflow=0
    )


@pytest.mark.parametrize(
    ("pool_size", "worker_threads", "caller_on_pool", "expected"),
    [
        (3, 1, False, 2),  # the resolution Job: one connection stays free for readers
        (3, 1, True, 1),  # a run session not yet connected on the same pool keeps one
        (24, 8, False, 2),  # eight actors share a pool of twenty-four evenly
        (1, 1, True, 1),  # never below one batch
    ],
)
def test_in_flight_batches_are_bounded_by_the_delegator_pool(
    monkeypatch, pool_size, worker_threads, caller_on_pool, expected
):
    engine = _engine(pool_size)
    monkeypatch.setattr(settings, "worker_threads", worker_threads)
    monkeypatch.setattr(governed_scoring.db_sessions, "get_session", lambda: Session(engine))
    caller = Session(engine if caller_on_pool else _engine(1))

    share = governed_scoring._batch_pool_share(
        caller, tenant_id=uuid.uuid4(), requester=uuid.uuid4()
    )

    assert share == expected
