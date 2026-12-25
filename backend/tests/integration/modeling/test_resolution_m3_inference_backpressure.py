"""Configured M3 runs stay inside their inference policy and wait out transient quota refusals."""

import threading
import time
import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import text
from sqlmodel import Session, select

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.models.modeling.serving import ModelInferenceRequest
from backend.modules.ontology.cross_project_resolution import adjudication as cross_project
from backend.modules.ontology.identity_resolution.candidates import governed_scoring, scorer_config
from backend.modules.ontology.identity_resolution.outcomes import DISTINCT
from backend.modules.ontology.identity_resolution.types import AdjudicatorFailedError
from backend.tests.integration.access.test_model_snapshot_access import (
    access_fixture as access_fixture,
)
from backend.tests.integration.access.test_model_snapshot_access import (
    iceberg_catalog as iceberg_catalog,
)
from backend.tests.integration.access.test_model_snapshot_access import (
    native_storage as native_storage,
)
from backend.tests.integration.access.test_model_snapshot_access import storage as storage
from backend.tests.integration.access.test_model_snapshot_access import world as world
from backend.tests.integration.modeling.test_resolution_m3_delegation import (
    scorer_access as scorer_access,
)
from backend.tests.support.entity_encoder_access import system_actor

pytestmark = [pytest.mark.integration, pytest.mark.parametrize("world", ["native"], indirect=True)]


def _set_policy(f, **values):
    assignments = ", ".join(f"{name}=:{name}" for name in values)
    with Session(f.world.owner_engine) as owner:
        owner.execute(
            text(
                f"UPDATE model_inference_policies SET {assignments} WHERE id="  # noqa: S608
                "(SELECT inference_policy_id FROM model_deployments WHERE id=:deployment)"
            ),
            {**values, "deployment": f.case.deployment},
        )
        owner.commit()


def _requests(f):
    with Session(f.world.owner_engine) as owner:
        return owner.exec(
            select(ModelInferenceRequest).where(ModelInferenceRequest.model_id == f.case.model)
        ).all()


def _scorer(f, monkeypatch, **kwargs):
    with system_actor(monkeypatch, f.world), Session(f.world.owner_engine) as owner:
        contract = owner.get(EntityResolutionContract, f.contract.id)
        return governed_scoring.configured_model_batch_scorer(
            owner, contract=contract, model_identity="m3-backpressure", **kwargs
        )


@pytest.fixture
def fast_backoff(monkeypatch):
    monkeypatch.setattr(governed_scoring, "ADMISSION_BACKOFF_INITIAL_SECONDS", 0.05)
    monkeypatch.setattr(governed_scoring, "ADMISSION_BACKOFF_MAX_SECONDS", 0.05)


def test_quota_of_one_scores_every_pair_serially(scorer_access, monkeypatch):
    f = scorer_access
    _set_policy(f, max_concurrent_requests=1)
    monkeypatch.setenv(scorer_config.LEARNED_SCORER_CONCURRENCY_ENV, "8")
    monkeypatch.setattr(governed_scoring, "M3_PAIR_TEXT_BYTES_PER_SECOND", 0)
    monkeypatch.setattr(
        governed_scoring,
        "configured_model_scoring_metadata",
        lambda *args, **kwargs: {
            "model_id": "m3-test",
            "render_version": 7,
            "outcome_auto_thresholds": {DISTINCT: 0.9, "same_entity": 0.9},
        },
    )
    # Slow provider calls keep each admitted request in flight long enough that
    # an unbounded dispatcher would collide with its own admitted batches.
    from backend.modules.modeling import inference

    provider = inference.AzureModelInferenceClient
    lock = threading.Lock()
    active, peak = 0, 0

    class SlowClient(provider):
        def predict(self, **kwargs):
            nonlocal active, peak
            with lock:
                active += 1
                peak = max(peak, active)
            time.sleep(0.2)
            try:
                return super().predict(**kwargs)
            finally:
                with lock:
                    active -= 1

    monkeypatch.setattr(inference, "AzureModelInferenceClient", SlowClient)
    entities = {
        entity_id: Entity(
            id=entity_id,
            project_id=f.world.f.project,
            canonical_name=f"Acme {index}",
            entity_type="organization",
            properties={},
            aliases=[],
            mention_count=1,
        )
        for index, entity_id in enumerate(uuid.uuid4() for _ in range(5))
    }
    ids = list(entities)
    pairs = {(ids[0], other): 0.8 for other in ids[1:]}
    with system_actor(monkeypatch, f.world), Session(f.world.owner_engine) as owner:
        contract = owner.get(EntityResolutionContract, f.contract.id)
        outcomes, backends = cross_project.adjudicate_pairs(
            owner,
            contract=contract,
            entities=entities,
            pairs=pairs,
            progress=None,
            checkpoint_store=None,
        )
    assert len(outcomes) == 4
    assert {resolution.outcome for resolution in outcomes.values()} == {DISTINCT}
    assert set(backends.values()) == {"learned_cross_encoder"}
    requests = _requests(f)
    assert [row.status for row in requests] == ["succeeded"] * 4
    assert len({row.idempotency_key for row in requests}) == 4
    assert sum(len(call["rows"]) for call in f.calls) == 4
    assert peak == 1


def _hold_a_slot(f, monkeypatch):
    """Score one batch in a thread whose provider call blocks until released."""

    from backend.modules.modeling import inference

    release, started = threading.Event(), threading.Event()
    provider = inference.AzureModelInferenceClient

    class BlockingClient(provider):
        def predict(self, **kwargs):
            if kwargs["payload"]["rows"][0]["left_text"] == "Blocker":
                started.set()
                assert release.wait(30)
            return super().predict(**kwargs)

    monkeypatch.setattr(inference, "AzureModelInferenceClient", BlockingClient)
    holder = _scorer(f, monkeypatch)
    errors: list[BaseException] = []

    def run():
        try:
            holder([["Blocker", "Blocker Inc"]])
        except BaseException as exc:  # surfaced by the test below
            errors.append(exc)

    thread = threading.Thread(target=run)
    thread.start()
    assert started.wait(30)
    return release, thread, errors


def test_concurrency_refusal_waits_for_the_slot_and_then_scores(
    scorer_access, monkeypatch, fast_backoff
):
    f = scorer_access
    _set_policy(f, max_concurrent_requests=1)
    release, thread, errors = _hold_a_slot(f, monkeypatch)
    waits = []

    def on_wait():
        waits.append(1)
        release.set()

    score = _scorer(f, monkeypatch, on_wait=on_wait)
    assert score.max_in_flight == 1
    assert score([["Acme", "Acme Inc"]]) == [{"outcome": DISTINCT, "confidence": 0.99}]
    thread.join(30)
    assert errors == [] and waits
    requests = _requests(f)
    assert sorted(row.status for row in requests) == ["succeeded", "succeeded"]
    assert len({row.idempotency_key for row in requests}) == 2


def test_sustained_refusal_holds_with_the_reason_after_the_deadline(
    scorer_access, monkeypatch, fast_backoff
):
    f = scorer_access
    _set_policy(f, max_concurrent_requests=1)
    monkeypatch.setattr(governed_scoring, "ADMISSION_WAIT_SECONDS", 0.3)
    release, thread, errors = _hold_a_slot(f, monkeypatch)
    try:
        score = _scorer(f, monkeypatch)
        with pytest.raises(
            AdjudicatorFailedError,
            match="kept refusing.*inference_concurrency_exceeded.*holding the run",
        ):
            score([["Acme", "Acme Inc"]])
        # Only the blocker was ever admitted: the held batch left no request.
        assert len(_requests(f)) == 1
    finally:
        release.set()
        thread.join(30)
    assert errors == []


@pytest.mark.parametrize(
    ("policy", "code", "prior_batches"),
    [
        ({"max_requests_per_day": 1}, "inference_daily_exceeded", 1),
        ({"monthly_budget_microusd": 0}, "inference_monthly_budget_exceeded", 0),
    ],
)
def test_daily_and_budget_refusals_hold_without_waiting(
    scorer_access, monkeypatch, policy, code, prior_batches
):
    f = scorer_access
    score = _scorer(f, monkeypatch)
    for index in range(prior_batches):
        score([[f"Prior {index}", "Prior Inc"]])
    _set_policy(f, **policy)
    monkeypatch.setattr(
        governed_scoring,
        "time",
        SimpleNamespace(
            monotonic=time.monotonic,
            sleep=lambda _seconds: pytest.fail("A non-transient refusal must not wait"),
        ),
    )
    before = len(_requests(f))
    with pytest.raises(AdjudicatorFailedError, match=f"\\({code}\\); holding the run"):
        score([["Other", "Other Inc"]])
    assert len(_requests(f)) == before
