"""Run and deployment lifecycle work stops multiplying: only claims dispatch it.

Reproduces the production shapes: a run status check whose delayed successor
arrived after the recovery sweep had already started a second chain, and a
deployment waiting for its Container App that re-enqueued itself without
writing the row, so every sweep added another chain.
"""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, Iterator

import pytest
from sqlalchemy import update
from sqlmodel import Session, select

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.access.users import User
from backend.models.base import utcnow
from backend.models.modeling.lifecycle import ModelRun, ModelRunStatus
from backend.models.modeling.serving import ModelDeployment
from backend.models.modeling.telemetry import ModelRunTelemetrySample
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.modeling import recovery
from backend.modules.modeling.admission import request_model_run_cancel
from backend.modules.modeling.azure_ml import AzureMLRequestError
from backend.modules.modeling.lifecycle_lanes import SUCCESSOR_GRACE_SECONDS
from backend.tests.integration.modeling.test_model_run_provider_reconciliation import _seed_run
from backend.tests.integration.modeling.test_modeling_inference import _seed_ready_deployment
from backend.tests.support.model_inference_fixtures import model_actor as model_actor
from backend.workers import model_deployments, modeling

pytestmark = pytest.mark.integration

PAST = timedelta(minutes=1)


class _Jobs:
    """Azure ML jobs client double that counts status checks."""

    def __init__(self, result: dict[str, Any] | BaseException | None = None) -> None:
        self.result = result if result is not None else {"properties": {"status": "Running"}}
        self.calls = 0
        self.during_call: Any = None

    def get_job(self, _name: str) -> dict[str, Any]:
        self.calls += 1
        if self.during_call is not None:
            self.during_call()
        if isinstance(self.result, BaseException):
            raise self.result
        return self.result

    def cancel_job(self, _name: str) -> dict[str, Any]:
        return {}


class _Apps:
    """Container Apps client double that counts control-plane calls."""

    def __init__(
        self, app: dict[str, Any] | None = None, delete_error: BaseException | None = None
    ) -> None:
        self.app = app
        self.delete_error = delete_error
        self.gets = 0
        self.deletes = 0

    def get_app_or_none(self, _name: str) -> dict[str, Any] | None:
        self.gets += 1
        return self.app

    def delete_app(self, _name: str) -> None:
        self.deletes += 1
        if self.delete_error is not None:
            raise self.delete_error


Messages = dict[str, list[tuple[Any, str | None, str, float]]]


def _patch_workers(monkeypatch: pytest.MonkeyPatch, session: Session, client: Any) -> Messages:
    """Route worker sessions to the test session; capture the successors workers send."""

    @contextmanager
    def same_session() -> Iterator[Session]:
        # Like a real worker session, closing discards whatever was not committed.
        try:
            yield session
        finally:
            session.rollback()

    monkeypatch.setattr(modeling.runtime, "get_session", same_session)
    monkeypatch.setattr(modeling, "_client", lambda: client)
    monkeypatch.setattr(model_deployments, "_client", lambda: client)
    successors: Messages = {"runs": [], "deployments": []}
    for module, name, kind in (
        (modeling, "send_model_run_message", "runs"),
        (model_deployments, "send_model_deployment_message", "deployments"),
    ):
        monkeypatch.setattr(
            module,
            name,
            lambda row_id, status, token, *, delay_seconds=0, kind=kind: successors[kind].append(
                (row_id, status, token, delay_seconds)
            ),
        )
    return successors


def _lapse(session: Session, row: Any) -> None:
    """Move a row past its successor's grace window, as if the successor was lost."""

    row.lifecycle_next_at = utcnow() - PAST
    session.add(row)
    session.commit()


def _sweep(
    monkeypatch: pytest.MonkeyPatch, session: Session
) -> dict[str, list[tuple[Any, str | None, str]]]:
    """Run both recovery sweeps and capture the lifecycle messages they enqueue."""

    sent: dict[str, list[tuple[Any, str | None, str]]] = {"runs": [], "deployments": []}
    monkeypatch.setattr(
        recovery,
        "send_model_run_message",
        lambda row_id, status, token: sent["runs"].append((row_id, status, token)),
    )
    monkeypatch.setattr(
        recovery,
        "send_model_deployment_message",
        lambda row_id, status, token: sent["deployments"].append((row_id, status, token)),
    )
    for lane in (
        "enqueue_model_run_cost_reconciliation",
        "enqueue_model_deployment_cost_reconciliation",
        "enqueue_admitted_inference_recovery",
        "enqueue_abandoned_inference_failure",
    ):
        monkeypatch.setattr(recovery, lane, lambda *_args, **_kwargs: None)
    recovery.recover_model_runs(session)
    recovery.recover_model_serving(session)
    return sent


def _running_run(session: Session, project: Project, actor: User, **fields: Any) -> ModelRun:
    run = _seed_run(session, project=project, actor=actor, status=ModelRunStatus.RUNNING.value)
    run.provider_job_id = modeling._job_name(run.id)
    run.started_at = utcnow()
    run.lifecycle_next_at = utcnow() - PAST
    for name, value in fields.items():
        setattr(run, name, value)
    session.add(run)
    session.commit()
    return run


def _deployment(session: Session, project: Project, actor: User, **fields: Any) -> ModelDeployment:
    """A deployment in its own project (each project admits one inference policy)."""

    own_project = Project(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        name=f"Lifecycle {uuid.uuid4().hex[:8]}",
        owner_id=actor.id,
    )
    session.add(own_project)
    session.commit()
    deployment = _seed_ready_deployment(session, project=own_project, actor=actor)
    deployment.lifecycle_next_at = utcnow() - PAST
    for name, value in fields.items():
        setattr(deployment, name, value)
    session.add(deployment)
    session.commit()
    return deployment


def _seconds_until(moment: datetime | None) -> float:
    assert moment is not None
    return (moment - datetime.now(timezone.utc)).total_seconds()


# --- run status-check lane ---


def test_sweep_dispatches_a_due_run_once_and_duplicate_deliveries_check_azure_once(
    db_session: Session, project: Project, admin_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = _running_run(db_session, project, admin_user)
    jobs = _Jobs()
    successors = _patch_workers(monkeypatch, db_session, jobs)

    first = _sweep(monkeypatch, db_session)["runs"]
    assert [(row_id, status) for row_id, status, _ in first] == [(run.id, "running")]
    assert _sweep(monkeypatch, db_session)["runs"] == []  # claimed: no second chain

    token = first[0][2]
    for _ in range(25):  # a redelivered message, or a backlog of duplicates
        modeling.reconcile_model_run.fn(str(run.id), token)

    db_session.refresh(run)
    assert jobs.calls == 1
    poll = modeling.settings.model_azure_poll_interval_seconds
    # One successor, carrying the rotated token, keeps the 20 s cadence; the sweep
    # leaves the run alone until a grace window after that.
    assert successors["runs"] == [(run.id, "running", run.lifecycle_claim_token, poll)]
    grace = SUCCESSOR_GRACE_SECONDS
    assert poll + grace - 5 <= _seconds_until(run.lifecycle_next_at) <= poll + grace
    assert _sweep(monkeypatch, db_session)["runs"] == []


def test_a_successor_and_a_sweep_dispatch_never_both_act(
    db_session: Session, project: Project, admin_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = _running_run(db_session, project, admin_user, lifecycle_claim_token="dispatch")
    jobs = _Jobs()
    successors = _patch_workers(monkeypatch, db_session, jobs)
    modeling.reconcile_model_run.fn(str(run.id), "dispatch")
    [(_, _, successor_token, _)] = successors["runs"]
    db_session.refresh(run)

    # The successor is late: the sweep recovers the run with a new token first.
    _lapse(db_session, run)
    [(_, _, sweep_token)] = _sweep(monkeypatch, db_session)["runs"]
    assert sweep_token != successor_token

    modeling.reconcile_model_run.fn(str(run.id), successor_token)
    modeling.reconcile_model_run.fn(str(run.id), sweep_token)
    modeling.reconcile_model_run.fn(str(run.id), successor_token)  # redelivered again

    assert jobs.calls == 2  # the first attempt, then exactly one of the two
    assert len(successors["runs"]) == 2


def test_a_started_successor_leaves_nothing_for_the_sweep(
    db_session: Session, project: Project, admin_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = _running_run(db_session, project, admin_user, lifecycle_claim_token="dispatch")
    jobs = _Jobs()
    successors = _patch_workers(monkeypatch, db_session, jobs)
    modeling.reconcile_model_run.fn(str(run.id), "dispatch")
    [(_, _, successor_token, _)] = successors["runs"]

    modeling.reconcile_model_run.fn(str(run.id), successor_token)

    assert jobs.calls == 2
    assert _sweep(monkeypatch, db_session)["runs"] == []


def test_a_lost_successor_is_recovered_by_the_sweep(
    db_session: Session, project: Project, admin_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = _running_run(db_session, project, admin_user, lifecycle_claim_token="dispatch")
    jobs = _Jobs()
    successors = _patch_workers(monkeypatch, db_session, jobs)
    modeling.reconcile_model_run.fn(str(run.id), "dispatch")
    successors["runs"].clear()  # the broker lost it
    assert _sweep(monkeypatch, db_session)["runs"] == []  # still inside the grace window

    db_session.refresh(run)
    _lapse(db_session, run)
    [(row_id, status, token)] = _sweep(monkeypatch, db_session)["runs"]
    assert (row_id, status) == (run.id, "running")

    modeling.reconcile_model_run.fn(str(run.id), token)
    assert jobs.calls == 2


def test_a_late_message_after_its_claim_lapsed_does_nothing(
    db_session: Session, project: Project, admin_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = _running_run(db_session, project, admin_user)
    jobs = _Jobs()
    _patch_workers(monkeypatch, db_session, jobs)

    [(_, _, lost_token)] = _sweep(monkeypatch, db_session)["runs"]
    run.lifecycle_next_at = utcnow() - PAST  # the message never arrived; the claim lapses
    db_session.add(run)
    db_session.commit()
    [(_, _, token)] = _sweep(monkeypatch, db_session)["runs"]
    assert token != lost_token

    modeling.reconcile_model_run.fn(str(run.id), lost_token)  # the old message, finally
    assert jobs.calls == 0
    modeling.reconcile_model_run.fn(str(run.id), token)
    assert jobs.calls == 1


def test_messages_queued_before_claims_existed_are_dropped(
    db_session: Session, project: Project, admin_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    queued = _seed_run(db_session, project=project, actor=admin_user)
    running = _running_run(db_session, project, admin_user, lifecycle_claim_token="live")
    jobs = _Jobs()
    _patch_workers(monkeypatch, db_session, jobs)

    modeling.submit_model_run.fn(str(queued.id))
    modeling.reconcile_model_run.fn(str(running.id))

    db_session.refresh(queued)
    db_session.refresh(running)
    assert jobs.calls == 0
    assert queued.status == ModelRunStatus.QUEUED.value
    assert running.lifecycle_claim_token == "live"


def test_an_attempt_that_lost_its_claim_mid_check_writes_nothing(
    db_session: Session, project: Project, admin_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = _running_run(db_session, project, admin_user, lifecycle_claim_token="dispatch")
    jobs = _Jobs({"properties": {"status": "Completed"}})

    def redispatch() -> None:
        db_session.execute(
            update(ModelRun).where(ModelRun.id == run.id).values(lifecycle_claim_token="newer")
        )
        db_session.commit()

    jobs.during_call = redispatch
    _patch_workers(monkeypatch, db_session, jobs)

    modeling.reconcile_model_run.fn(str(run.id), "dispatch")

    db_session.refresh(run)
    assert jobs.calls == 1
    assert run.status == ModelRunStatus.RUNNING.value
    assert run.lifecycle_claim_token == "newer"
    samples = db_session.exec(
        select(ModelRunTelemetrySample).where(ModelRunTelemetrySample.run_id == run.id)
    ).all()
    assert samples == []


def test_a_throttled_status_check_backs_off_no_sooner_than_retry_after(
    db_session: Session, project: Project, admin_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = _running_run(db_session, project, admin_user, lifecycle_claim_token="dispatch")
    jobs = _Jobs(AzureMLRequestError("get job", 429, "Too many", retry_after_seconds=600))
    successors = _patch_workers(monkeypatch, db_session, jobs)

    modeling.reconcile_model_run.fn(str(run.id), "dispatch")

    db_session.refresh(run)
    assert run.status == ModelRunStatus.RUNNING.value
    assert run.progress["reconcile_failures"] == 1
    [(_, _, _, delay)] = successors["runs"]
    assert delay == 600


def test_a_denied_status_check_fails_the_run_visibly_and_is_never_dispatched_again(
    db_session: Session, project: Project, admin_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = _running_run(db_session, project, admin_user, lifecycle_claim_token="dispatch")
    jobs = _Jobs(AzureMLRequestError("get job", 403, "AuthorizationFailed"))
    _patch_workers(monkeypatch, db_session, jobs)

    modeling.reconcile_model_run.fn(str(run.id), "dispatch")

    db_session.refresh(run)
    assert run.status == ModelRunStatus.FAILED.value
    assert run.terminal_error_code == "azure_status_check_denied"
    assert "AuthorizationFailed" in (run.terminal_error_message or "")
    assert run.cost_reconciliation_status == "pending"  # the job existed; billing still reconciles
    assert run.lifecycle_next_at is None
    assert run.lifecycle_claim_token is None
    assert _sweep(monkeypatch, db_session)["runs"] == []


def test_status_checks_end_after_the_consecutive_failure_limit(
    db_session: Session, project: Project, admin_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    limit = modeling.settings.model_azure_reconcile_max_failures
    run = _running_run(
        db_session,
        project,
        admin_user,
        lifecycle_claim_token="dispatch",
        progress={"reconcile_failures": limit - 2},
    )
    _patch_workers(monkeypatch, db_session, _Jobs(TimeoutError("ARM unreachable")))

    modeling.reconcile_model_run.fn(str(run.id), "dispatch")
    db_session.refresh(run)
    assert run.status == ModelRunStatus.RUNNING.value

    run.lifecycle_claim_token = "again"
    db_session.add(run)
    db_session.commit()
    modeling.reconcile_model_run.fn(str(run.id), "again")

    db_session.refresh(run)
    assert run.status == ModelRunStatus.FAILED.value
    assert run.terminal_error_code == "azure_status_check_exhausted"
    assert run.progress["reconcile_failures"] == limit
    assert run.lifecycle_next_at is None


@pytest.mark.parametrize("branch_deleted", [False, True])
def test_branch_owned_runs_are_claimed_inside_their_branch(
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
    branch_deleted: bool,
) -> None:
    """Including a deleted branch's run: its Azure job still needs checking and billing."""

    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Lifecycle branch",
        clock_at=utcnow(),
    )
    db_session.add(branch)
    db_session.commit()
    with selected_branch_scope(branch.id):
        run = _running_run(db_session, project, admin_user)
        run_id, branch_id = run.id, run.project_branch_id
    assert branch_id == branch.id
    if branch_deleted:
        branch.status = "deleted"
        branch.archived_at = utcnow()
        db_session.add(branch)
        db_session.commit()

    sent = _sweep(monkeypatch, db_session)["runs"]

    assert [row_id for row_id, _, _ in sent] == [run_id]

    # The worker records the job's status, and its end, in the same branch.
    successors = _patch_workers(
        monkeypatch, db_session, _Jobs({"properties": {"status": "Failed"}})
    )
    modeling.reconcile_model_run.fn(str(run_id), sent[0][2])

    settled = db_session.exec(
        select(ModelRun)
        .where(ModelRun.id == run_id)
        .execution_options(include_all_project_branches=True, populate_existing=True)
    ).one()
    assert (settled.status, settled.cost_reconciliation_status) == ("failed", "pending")
    assert successors["runs"] == []


def test_dispatch_after_admission_claims_the_run_once(
    db_session: Session, project: Project, admin_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = _seed_run(db_session, project=project, actor=admin_user)
    sent = _patch_workers(monkeypatch, db_session, _Jobs())["runs"]

    assert modeling.dispatch_model_run(run.id) is True
    assert modeling.dispatch_model_run(run.id) is False  # the first claim still holds it

    db_session.refresh(run)
    assert sent == [(run.id, "queued", run.lifecycle_claim_token, 0)]
    assert _sweep(monkeypatch, db_session)["runs"] == []


def test_a_cancel_request_wakes_a_waiting_run_but_leaves_a_running_one_to_its_attempt(
    db_session: Session, project: Project, admin_user: User
) -> None:
    later = utcnow() + timedelta(minutes=5)
    idle = _running_run(db_session, project, admin_user, lifecycle_next_at=later)
    queued = _running_run(
        db_session, project, admin_user, lifecycle_next_at=later, lifecycle_claim_token="d-queued"
    )
    running = _running_run(
        db_session, project, admin_user, lifecycle_next_at=later, lifecycle_claim_token="x-running"
    )

    for run in (idle, queued, running):
        request_model_run_cancel(db_session, run=run, actor_id=admin_user.id)
    db_session.commit()

    assert idle.lifecycle_next_at is None  # due now: the API claims it at once
    assert queued.lifecycle_next_at is None  # the waiting successor will be stranded
    assert running.lifecycle_next_at == later  # the running attempt sees the request
    assert running.lifecycle_claim_token == "x-running"
