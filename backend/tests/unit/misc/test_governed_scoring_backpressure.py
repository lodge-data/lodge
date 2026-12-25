"""Configured M3 treats transient inference quota refusals as backpressure, not failure."""

from __future__ import annotations

import threading
import time
import uuid
from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from backend.modules.modeling.errors import ModelInferenceError
from backend.modules.modeling.standard_setup import standard_request_concurrency
from backend.modules.ontology.identity_resolution.candidates import (
    governed_scoring,
    scorer_config,
    scoring_backends,
)
from backend.modules.ontology.identity_resolution.outcomes import DISTINCT, PairResolution
from backend.modules.ontology.identity_resolution.types import (
    AdjudicatorFailedError,
    ResolutionRunCancelled,
)

_PREDICTION = {"outcome": DISTINCT, "confidence": 0.99}


class _Clock:
    """Deterministic monotonic clock that advances only when the scorer sleeps."""

    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


@pytest.fixture
def governed(monkeypatch):
    """A configured M3 scorer whose admission outcomes the test scripts."""

    contract = SimpleNamespace(
        id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        metadata_json={
            "resolution_scoring_method": "configured_model",
            "learned_scorer_deployment_id": str(uuid.uuid4()),
        },
    )
    clock = _Clock()
    keys: list[str] = []
    outcomes: list[Exception | None] = []
    monkeypatch.setattr(governed_scoring, "time", clock)
    monkeypatch.setattr(
        governed_scoring, "validate_resolution_model_selection", lambda *args, **kwargs: None
    )
    monkeypatch.setattr(governed_scoring, "scorer_requester", lambda c: uuid.uuid4())
    monkeypatch.setattr(
        governed_scoring,
        "_deployment_serving",
        lambda *args: (1, "m3.example.azurecontainerapps.io"),
    )
    monkeypatch.setattr(governed_scoring, "_batch_pool_share", lambda *args, **kwargs: 3)
    monkeypatch.setattr(
        governed_scoring,
        "delegated_scorer_session",
        lambda *args, **kwargs: nullcontext(SimpleNamespace(commit=lambda: None)),
    )

    def admit(*_args, **kwargs):
        keys.append(kwargs["idempotency_key"])
        outcome = outcomes.pop(0) if outcomes else None
        if outcome is not None:
            raise outcome
        return SimpleNamespace(
            replay=SimpleNamespace(
                predictions=[_PREDICTION for _ in kwargs["rows"]],
                telemetry={"governed_pair_schema": "identity_evidence_v1"},
            )
        )

    monkeypatch.setattr(governed_scoring.inference, "admit_inference", admit)
    waits: list[int] = []

    def build(on_wait=None):
        return governed_scoring.configured_model_batch_scorer(
            object(),
            contract=contract,
            model_identity="m3-test",
            on_wait=on_wait if on_wait is not None else (lambda: waits.append(1)),
        )

    return SimpleNamespace(
        build=build, contract=contract, clock=clock, keys=keys, outcomes=outcomes, waits=waits
    )


def _refusal(code: str) -> ModelInferenceError:
    return ModelInferenceError(code, f"refused: {code}", status_code=429)


@pytest.mark.parametrize("code", ["inference_concurrency_exceeded", "inference_rate_exceeded"])
def test_transient_refusal_waits_then_admits_under_the_same_key(governed, code):
    governed.outcomes.extend([_refusal(code), _refusal(code), None])
    score = governed.build()
    assert score([["Acme", "Acme Inc"]]) == [_PREDICTION]
    assert governed.clock.sleeps == [1.0, 2.0]
    assert len(governed.waits) == 2
    # A refusal persists nothing, so each retry is the first real admission of
    # this exact batch: one key, never a second billable request.
    assert len(governed.keys) == 3 and len(set(governed.keys)) == 1


def test_backoff_is_capped_and_the_run_holds_at_the_deadline(governed):
    governed.outcomes.extend([_refusal("inference_concurrency_exceeded")] * 1000)
    score = governed.build()
    with pytest.raises(AdjudicatorFailedError) as held:
        score([["Acme", "Acme Inc"]])
    message = str(held.value)
    assert "kept refusing" in message
    assert "inference_concurrency_exceeded" in message
    assert "at most 1 request(s) in flight" in message
    assert "holding the run" in message
    assert max(governed.clock.sleeps) == governed_scoring.ADMISSION_BACKOFF_MAX_SECONDS
    assert sum(governed.clock.sleeps) <= governed_scoring.ADMISSION_WAIT_SECONDS
    assert len(set(governed.keys)) == 1


@pytest.mark.parametrize(
    "code",
    [
        "inference_daily_exceeded",
        "inference_monthly_budget_exceeded",
        "inference_request_budget_exceeded",
        "compute_allowance_exhausted",
    ],
)
def test_daily_budget_and_compute_refusals_hold_immediately(governed, code):
    governed.outcomes.append(_refusal(code))
    score = governed.build()
    with pytest.raises(AdjudicatorFailedError, match=f"refused: {code} \\({code}\\); holding"):
        score([["Acme", "Acme Inc"]])
    assert governed.clock.sleeps == [] and governed.waits == []
    assert len(governed.keys) == 1


def test_a_cancel_observed_while_waiting_stops_the_run(governed):
    governed.outcomes.extend([_refusal("inference_concurrency_exceeded")] * 3)

    def cancelled():
        raise ResolutionRunCancelled("cancelled by an operator")

    score = governed.build(on_wait=cancelled)
    with pytest.raises(ResolutionRunCancelled):
        score([["Acme", "Acme Inc"]])
    assert governed.clock.sleeps == []


def test_payload_split_halves_still_back_off(governed):
    governed.outcomes.extend(
        [
            ModelInferenceError("inference_payload_limit", "too big", status_code=413),
            _refusal("inference_rate_exceeded"),
            None,
            None,
        ]
    )
    score = governed.build()
    assert score([["A", "B"], ["C", "D"]]) == [_PREDICTION, _PREDICTION]
    assert governed.clock.sleeps == [1.0]


def test_remote_dispatch_never_exceeds_the_governed_in_flight_bound(monkeypatch):
    monkeypatch.setenv(scorer_config.LEARNED_SCORER_CONCURRENCY_ENV, "8")
    lock = threading.Lock()
    active, peak, scored = 0, 0, []

    def score_batch(pairs):
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
        time.sleep(0.02)
        with lock:
            active -= 1
            scored.extend(pair[0] for pair in pairs)
        return [_PREDICTION for _ in pairs]

    keys = [f"{uuid.uuid4()}:{uuid.uuid4()}" for _ in range(6)]
    result = scoring_backends._score_pairs_remote(
        "https://model.azurecontainerapps.io",
        keys,
        [[key, "right"] for key in keys],
        batch_size=1,
        model_identity="m3-test",
        score_batch=score_batch,
        max_in_flight=1,
    )
    assert peak == 1
    assert sorted(scored) == sorted(keys)
    assert result == {key: PairResolution.from_payload(_PREDICTION) for key in keys}


def _profile(*, concurrent_requests, max_replicas, gpu_rate=0):
    return SimpleNamespace(
        id=uuid.uuid4(),
        concurrent_requests=concurrent_requests,
        max_replicas=max_replicas,
        request_timeout_seconds=60,
        cpu_rate_microusd_per_second=0,
        cpu_millicores=1000,
        memory_gib_rate_microusd_per_second=0,
        memory_mib=1024,
        gpu_rate_microusd_per_second=gpu_rate,
        accelerator_count=1,
    )


def test_standard_policy_concurrency_is_serving_capacity_not_gpu_training_slots():
    extractor = _profile(concurrent_requests=4, max_replicas=2)
    scorer = _profile(concurrent_requests=8, max_replicas=3)
    assert (
        standard_request_concurrency([extractor, scorer, scorer], monthly_budget_microusd=10**12)
        == 4 * 2 + 8 * 3
    )


def test_standard_policy_concurrency_never_outruns_the_monthly_budget():
    # Worst case is 60 s at 1,000 micro-USD/s: 60,000 per request.
    costly = _profile(concurrent_requests=10, max_replicas=10, gpu_rate=1_000)
    assert standard_request_concurrency([costly], monthly_budget_microusd=180_000) == 3
    assert standard_request_concurrency([costly], monthly_budget_microusd=60_000) == 1
