"""Durability tests for ambiguous Azure ML job submission and observation.

Each actor call carries the lifecycle claim token the dispatcher recorded on
the run (see ``backend.modules.modeling.lifecycle_lanes``); the outcome is the
run's next scheduled check, never a self-enqueued message.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from contextlib import contextmanager
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Iterator

import pytest
from dramatiq.middleware import Shutdown
from dramatiq.middleware.time_limit import TimeLimitExceeded
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.modeling.lifecycle import ModelAsset, ModelRun, ModelRunStatus
from backend.models.projects.projects import Project
from backend.modules.modeling.azure_ml import AzureMLRequestError
from backend.modules.modeling.lifecycle_lanes import SUCCESSOR_GRACE_SECONDS
from backend.modules.modeling.snapshot_access import register_run
from backend.tests.integration.modeling.test_modeling_capacity import _profile, _run
from backend.tests.support.acting_person import acting_as
from backend.tests.support.branch_worker import branch_worker_scope
from backend.tests.support.model_inference_fixtures import model_actor as model_actor
from backend.workers import modeling

pytestmark = pytest.mark.integration


def _seed_run(
    session: Session,
    *,
    project: Project,
    actor: User,
    status: str = ModelRunStatus.QUEUED.value,
) -> ModelRun:
    profile = _profile(tenant_id=project.tenant_id, actor_id=actor.id, name=str(uuid.uuid4()))
    model = ModelAsset(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"provider-reconcile-{uuid.uuid4()}",
        task_type="classification",
        target_column="label",
        input_schema={"columns": []},
        output_schema={"columns": []},
        training_spec={},
        release_policy={},
        created_by=actor.id,
        updated_by=actor.id,
    )
    session.add_all([profile, model])
    session.flush()
    run = _run(
        model=model,
        profile=profile,
        actor_id=actor.id,
        status=status,
        admitted_at=datetime.now(timezone.utc),
        reserved=2_000_000,
        actual=None,
    )
    run.run_spec = {"inputs": []}
    session.add(run)
    session.flush()
    if status == ModelRunStatus.QUEUED.value:
        # Admission records who asked and what the run may read, as the request does.
        with acting_as(actor, project.tenant_id):
            register_run(session, run)
    session.commit()
    return run


def _claim(session: Session, run: ModelRun, token: str = "dispatch") -> str:
    """Record the claim token a dispatcher would have put on the run."""

    run.lifecycle_claim_token = token
    session.add(run)
    session.commit()
    return token


#: One captured successor message: (run id, status, claim token, delay seconds).
Sent = list[tuple[uuid.UUID, str | None, str, float]]


def _capture_successors(monkeypatch: pytest.MonkeyPatch) -> Sent:
    """Capture the successor messages workers enqueue after their outcome commits."""

    sent: Sent = []
    monkeypatch.setattr(
        modeling,
        "send_model_run_message",
        lambda run_id, status, token, *, delay_seconds=0: sent.append(
            (run_id, status, token, delay_seconds)
        ),
    )
    return sent


def _assert_successor(run: ModelRun, sent: Sent, low: float, high: float) -> None:
    """The run was handed to one successor carrying its new token, ``low``..``high`` s out.

    The sweep may recover the run only a grace window after that.
    """

    assert len(sent) == 1, sent
    run_id, _, token, delay = sent[0]
    assert run_id == run.id
    assert token == run.lifecycle_claim_token
    assert token.startswith("d")
    assert low - 1 <= delay <= high + 1, delay
    assert run.lifecycle_next_at is not None
    wait = (run.lifecycle_next_at - datetime.now(timezone.utc)).total_seconds()
    grace = SUCCESSOR_GRACE_SECONDS
    assert delay + grace - 5 <= wait <= delay + grace + 1, wait


def _patch_session(
    monkeypatch: pytest.MonkeyPatch,
    session: Session,
) -> Sent:
    # Like a real worker session, closing discards whatever was not committed.
    _patch_worker_session(monkeypatch, session, on_close=session.rollback)
    return _capture_successors(monkeypatch)


def _patch_worker_session(
    monkeypatch: pytest.MonkeyPatch, session: Session, *, on_close: Callable[[], None]
) -> None:
    """Hand the worker the test's session; the governed reader it opens inside shares it."""

    governed_reader = modeling.runtime.get_session
    is_open = False

    @contextmanager
    def worker_session() -> Iterator[Session]:
        nonlocal is_open
        if is_open:
            with governed_reader() as reader:
                yield reader
            return
        is_open = True
        try:
            yield session
        finally:
            is_open = False
            on_close()

    monkeypatch.setattr(modeling.runtime, "get_session", worker_session)


def _patch_submission(
    monkeypatch: pytest.MonkeyPatch,
    *,
    failure: BaseException,
) -> None:
    class Client:
        def check_quota(self, **_kwargs: object) -> dict[str, int]:
            return {"available_cores": 100}

        def create_job(self, _name: str, _payload: dict[str, object]) -> dict[str, object]:
            raise failure

    monkeypatch.setattr(modeling, "_client", Client)
    monkeypatch.setattr(
        modeling.AzureMLJobConfig,
        "from_settings",
        lambda _settings: SimpleNamespace(job_identity_resource_id="/identity/test"),
    )
    monkeypatch.setattr(modeling, "azure_ml_staging_backend", lambda _settings: object())
    monkeypatch.setattr(modeling, "get_object_storage", lambda: object())
    monkeypatch.setattr(
        modeling,
        "stage_run_inputs",
        lambda *_args, **_kwargs: ("manifest", {}, "output"),
    )
    monkeypatch.setattr(modeling, "build_command_job_payload", lambda **_kwargs: {})


def _submit(session: Session, run: ModelRun, token: str) -> None:
    """Deliver the submission message with the system authority its worker has."""

    run_id = str(run.id)
    with branch_worker_scope(session):
        modeling.submit_model_run.fn(run_id, token)


def test_submit_ambiguous_network_outcome_persists_identity_and_reconciles(
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run = _seed_run(db_session, project=project, actor=admin_user)
    token = _claim(db_session, run)
    sent = _patch_session(monkeypatch, db_session)
    _patch_submission(monkeypatch, failure=TimeoutError("response lost"))

    _submit(db_session, run, token)

    db_session.refresh(run)
    assert run.status == ModelRunStatus.PROVISIONING.value
    assert run.provider_job_id == modeling._job_name(run.id)
    assert run.phase == "provider_reconciliation_pending"
    assert run.progress["reconcile_failures"] == 1
    poll = modeling.settings.model_azure_poll_interval_seconds
    _assert_successor(run, sent, poll / 2, poll)


def test_submit_stages_inputs_after_each_worker_session_closes(
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Production sessions close after each block; staging must not reload a detached run."""

    run = _seed_run(db_session, project=project, actor=admin_user)
    token = _claim(db_session, run)
    run_id = run.id

    _patch_worker_session(monkeypatch, db_session, on_close=db_session.expunge_all)
    sent = _capture_successors(monkeypatch)
    _patch_submission(monkeypatch, failure=RuntimeError("unused"))
    monkeypatch.setattr(
        modeling,
        "_client",
        lambda: SimpleNamespace(
            check_quota=lambda **_kwargs: {"available_cores": 100},
            create_job=lambda _name, _payload: {"properties": {"status": "Starting"}},
        ),
    )

    _submit(db_session, run, token)

    stored = db_session.get(ModelRun, run_id)
    assert stored is not None
    db_session.refresh(stored)
    assert stored.status == ModelRunStatus.RUNNING.value
    assert stored.phase == "azure_job_submitted"
    poll = modeling.settings.model_azure_poll_interval_seconds
    _assert_successor(stored, sent, poll, poll)


def test_submit_definitive_validation_rejection_fails_without_provider_cost(
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run = _seed_run(db_session, project=project, actor=admin_user)
    token = _claim(db_session, run)
    sent = _patch_session(monkeypatch, db_session)
    _patch_submission(
        monkeypatch,
        failure=AzureMLRequestError("create job", 400, "invalid command"),
    )

    _submit(db_session, run, token)

    db_session.refresh(run)
    assert run.status == ModelRunStatus.FAILED.value
    assert run.terminal_error_code == "azure_submission_rejected"
    assert run.provider_job_id is None
    assert run.cost_reconciliation_status == "not_incurred"
    assert run.actual_cost_microusd == 0
    assert run.lifecycle_next_at is None
    assert run.lifecycle_claim_token is None
    assert sent == []


def test_submit_shutdown_before_provider_call_requeues_safe_pre_provider_work(
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run = _seed_run(db_session, project=project, actor=admin_user)
    token = _claim(db_session, run)

    class Client:
        def check_quota(self, **_kwargs: object) -> dict[str, int]:
            raise Shutdown()

    sent = _patch_session(monkeypatch, db_session)
    monkeypatch.setattr(modeling, "_client", Client)
    monkeypatch.setattr(
        modeling.AzureMLJobConfig,
        "from_settings",
        lambda _settings: SimpleNamespace(job_identity_resource_id="/identity/test"),
    )

    with pytest.raises(Shutdown):
        _submit(db_session, run, token)

    db_session.refresh(run)
    assert run.status == ModelRunStatus.QUEUED.value
    assert run.phase == "submission_interrupted"
    assert run.provider_job_id is None
    _assert_successor(run, sent, 0, 0)  # resubmitted at once


@pytest.mark.parametrize("failure", [Shutdown(), TimeLimitExceeded()])
def test_submit_interrupt_hands_ambiguous_provider_outcome_to_reconciliation(
    failure: BaseException,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run = _seed_run(db_session, project=project, actor=admin_user)
    token = _claim(db_session, run)
    sent = _patch_session(monkeypatch, db_session)
    _patch_submission(monkeypatch, failure=failure)

    with pytest.raises(type(failure)):
        _submit(db_session, run, token)

    db_session.refresh(run)
    assert run.provider_job_id == modeling._job_name(run.id)
    assert run.status == ModelRunStatus.PROVISIONING.value
    assert run.progress["reconcile_failures"] == 0
    poll = modeling.settings.model_azure_poll_interval_seconds
    _assert_successor(run, sent, poll, poll)


def test_reconcile_adopts_missing_deterministic_identity_and_recovers_after_timeout(
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run = _seed_run(
        db_session,
        project=project,
        actor=admin_user,
        status=ModelRunStatus.PROVISIONING.value,
    )
    observed_names: list[str] = []
    observations: Iterator[dict[str, object] | BaseException] = iter(
        [TimeoutError("transient ARM timeout"), {"properties": {"status": "Completed"}}]
    )

    class Client:
        def get_job(self, name: str) -> dict[str, object]:
            observed_names.append(name)
            result = next(observations)
            if isinstance(result, BaseException):
                raise result
            return result

    sent = _patch_session(monkeypatch, db_session)
    monkeypatch.setattr(modeling, "_client", Client)
    monkeypatch.setattr(modeling, "azure_ml_staging_backend", lambda _settings: object())
    monkeypatch.setattr(modeling, "finalize_succeeded_run", lambda *_args, **_kwargs: None)

    modeling.reconcile_model_run.fn(str(run.id), _claim(db_session, run))
    db_session.refresh(run)
    assert run.status == ModelRunStatus.PROVISIONING.value
    assert run.provider_job_id == modeling._job_name(run.id)
    assert run.progress["reconcile_failures"] == 1
    poll = modeling.settings.model_azure_poll_interval_seconds
    _assert_successor(run, sent, poll / 2, poll)
    sent.clear()

    modeling.reconcile_model_run.fn(str(run.id), _claim(db_session, run, "second-dispatch"))
    db_session.refresh(run)
    assert run.status == ModelRunStatus.SUCCEEDED.value
    assert run.phase == "provider_completed"
    assert run.started_at is not None
    assert observed_names == [modeling._job_name(run.id), modeling._job_name(run.id)]
    assert run.lifecycle_next_at is None
    assert run.lifecycle_claim_token is None


def test_reconcile_legacy_cancel_with_confirmed_absent_job_finishes_locally(
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run = _seed_run(
        db_session,
        project=project,
        actor=admin_user,
        status=ModelRunStatus.PROVISIONING.value,
    )
    run.cancel_requested_at = datetime.now(timezone.utc)
    db_session.add(run)
    db_session.commit()
    cancel_calls: list[str] = []

    class Client:
        def get_job(self, _name: str) -> dict[str, object]:
            raise AzureMLRequestError("get job", 404, "not found")

        def cancel_job(self, name: str) -> dict[str, object]:
            cancel_calls.append(name)
            return {}

    sent = _patch_session(monkeypatch, db_session)
    monkeypatch.setattr(modeling, "_client", Client)

    modeling.reconcile_model_run.fn(str(run.id), _claim(db_session, run))

    db_session.refresh(run)
    assert run.lifecycle_next_at is None
    assert run.lifecycle_claim_token is None
    assert sent == []
    assert run.status == ModelRunStatus.CANCELLED.value
    assert run.phase == "cancelled_before_submission"
    assert run.provider_job_id is None
    assert run.cost_reconciliation_status == "not_incurred"
    assert run.actual_cost_microusd == 0
    assert cancel_calls == []


@pytest.mark.parametrize("failure", [Shutdown(), TimeLimitExceeded()])
def test_reconcile_interrupt_preserves_live_run_and_hands_off_without_spending_retry_budget(
    failure: BaseException,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run = _seed_run(
        db_session,
        project=project,
        actor=admin_user,
        status=ModelRunStatus.RUNNING.value,
    )
    run.provider_job_id = modeling._job_name(run.id)
    db_session.add(run)
    db_session.commit()

    class Client:
        def get_job(self, _name: str) -> dict[str, object]:
            raise failure

    sent = _patch_session(monkeypatch, db_session)
    monkeypatch.setattr(modeling, "_client", Client)

    with pytest.raises(type(failure)):
        modeling.reconcile_model_run.fn(str(run.id), _claim(db_session, run))

    db_session.refresh(run)
    assert run.status == ModelRunStatus.RUNNING.value
    assert run.phase == "provider_reconciliation_pending"
    assert run.progress["reconcile_failures"] == 0
    poll = modeling.settings.model_azure_poll_interval_seconds
    _assert_successor(run, sent, poll, poll)


def test_reconcile_repeated_observation_failures_stay_nonterminal_below_the_limit(
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run = _seed_run(
        db_session,
        project=project,
        actor=admin_user,
        status=ModelRunStatus.RUNNING.value,
    )
    run.provider_job_id = modeling._job_name(run.id)
    db_session.add(run)
    db_session.commit()

    class Client:
        def get_job(self, _name: str) -> dict[str, object]:
            raise TimeoutError("provider observation unavailable")

    sent = _patch_session(monkeypatch, db_session)
    monkeypatch.setattr(modeling, "_client", Client)
    cap = 60
    monkeypatch.setattr(modeling.settings, "model_azure_reconcile_max_backoff_seconds", cap)

    for attempt in range(3):
        modeling.reconcile_model_run.fn(str(run.id), _claim(db_session, run, f"d{attempt}"))

    db_session.refresh(run)
    assert run.status == ModelRunStatus.RUNNING.value
    assert run.terminal_error_code is None
    assert run.progress["reconcile_failures"] == 3
    assert run.progress["reconciliation_policy"] == "bounded_retry"
    assert len(sent) == 3
    _assert_successor(run, sent[-1:], cap / 2, cap)


def test_model_run_actors_request_graceful_shutdown_notification() -> None:
    assert modeling.submit_model_run.options.get("notify_shutdown") is True
    assert modeling.reconcile_model_run.options.get("notify_shutdown") is True
