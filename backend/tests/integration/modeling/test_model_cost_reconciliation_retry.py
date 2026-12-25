"""Cost reconciliation stops multiplying: the sweep is the only dispatcher.

Reproduces the production loop shape: model runs whose Azure cost query was
throttled (429) or denied (401) were redelivered by their own successors and
re-dispatched by the recovery sweep on every pass, so each row grew another
message chain every five minutes.
"""

from __future__ import annotations

import importlib
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, Iterator

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.modeling.lifecycle import ModelRun, ModelRunStatus
from backend.models.modeling.serving import ModelDeployment
from backend.models.projects.projects import Project
from backend.modules.modeling import recovery
from backend.modules.modeling.azure_ml import AzureMLRequestError
from backend.tests.integration.modeling.test_model_run_provider_reconciliation import _seed_run
from backend.tests.integration.modeling.test_modeling_inference import _seed_ready_deployment
from backend.tests.support.model_inference_fixtures import model_actor as model_actor
from backend.workers import model_deployment_costs, model_run_costs

pytestmark = pytest.mark.integration


class _Client:
    def __init__(self, failure: BaseException | None = None, cost: int | None = None) -> None:
        self.failure = failure
        self.cost = cost
        self.calls = 0

    def query_run_cost(self, **_kwargs: object) -> int | None:
        return self.query_tagged_cost()

    def query_tagged_cost(self, **_kwargs: object) -> int | None:
        self.calls += 1
        if self.failure is not None:
            raise self.failure
        return self.cost


def _patch_workers(monkeypatch: pytest.MonkeyPatch, session: Session, client: _Client) -> None:
    @contextmanager
    def same_session() -> Iterator[Session]:
        yield session

    monkeypatch.setattr(model_run_costs.runtime, "get_session", same_session)
    monkeypatch.setattr(model_run_costs, "_cost_client", lambda: client)
    monkeypatch.setattr(model_deployment_costs, "_cost_client", lambda: client)


def _sweep(monkeypatch: pytest.MonkeyPatch, session: Session) -> dict[str, list[tuple[Any, str]]]:
    """Run both recovery sweeps and capture the cost messages they enqueue."""

    sent: dict[str, list[tuple[Any, str]]] = {"runs": [], "deployments": []}
    monkeypatch.setattr(
        recovery,
        "enqueue_model_run_cost_reconciliation",
        lambda row_id, token: sent["runs"].append((row_id, token)),
    )
    monkeypatch.setattr(
        recovery,
        "enqueue_model_deployment_cost_reconciliation",
        lambda row_id, token: sent["deployments"].append((row_id, token)),
    )
    for lane in (
        "send_model_run_message",
        "send_model_deployment_message",
        "enqueue_admitted_inference_recovery",
        "enqueue_abandoned_inference_failure",
    ):
        monkeypatch.setattr(recovery, lane, lambda *_args, **_kwargs: None)
    recovery.recover_model_runs(session)
    recovery.recover_model_serving(session)
    return sent


def _due_run(
    session: Session, project: Project, actor: User, *, due_in: timedelta = -timedelta(minutes=1)
) -> ModelRun:
    run = _seed_run(session, project=project, actor=actor, status=ModelRunStatus.SUCCEEDED.value)
    now = datetime.now(timezone.utc)
    run.provider_job_id = f"lodge-run-{run.id}"
    run.completed_at = now - timedelta(days=2)
    run.cost_reconciliation_status = "pending"
    run.cost_next_attempt_at = now + due_in
    session.add(run)
    session.commit()
    return run


def _due_deployment(session: Session, project: Project, actor: User) -> ModelDeployment:
    deployment = _seed_ready_deployment(session, project=project, actor=actor)
    now = datetime.now(timezone.utc)
    deployment.status = "stopped"
    deployment.stopped_at = now - timedelta(days=2)
    deployment.cost_reconciliation_status = "pending"
    deployment.cost_next_attempt_at = now - timedelta(minutes=1)
    session.add(deployment)
    session.commit()
    return deployment


def test_throttled_run_is_dispatched_once_and_scheduled_by_its_backoff(
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run = _due_run(db_session, project, admin_user)
    client = _Client(
        AzureMLRequestError("query tagged run cost", 429, "Too many", retry_after_seconds=1_800)
    )
    _patch_workers(monkeypatch, db_session, client)

    first = _sweep(monkeypatch, db_session)["runs"]
    assert [row_id for row_id, _ in first] == [run.id]
    assert _sweep(monkeypatch, db_session)["runs"] == []  # claimed: not dispatched again

    _, token = first[0]
    for _ in range(25):  # a redelivered message, or a backlog of duplicates
        model_run_costs.reconcile_model_run_cost.fn(str(run.id), token)

    db_session.refresh(run)
    assert client.calls == 1
    assert run.cost_reconciliation_status == "pending"
    assert run.cost_reconciliation_attempts == 1
    assert run.cost_next_attempt_at is not None
    wait = run.cost_next_attempt_at - datetime.now(timezone.utc)
    assert timedelta(minutes=29) < wait <= timedelta(minutes=30)
    state = run.provider_state["cost_reconciliation"]
    assert state["consecutive_failures"] == 1
    assert state["error_status_code"] == 429
    assert "claim_token" not in state
    assert _sweep(monkeypatch, db_session)["runs"] == []


def test_a_run_before_its_scheduled_attempt_is_not_dispatched(
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run = _due_run(db_session, project, admin_user, due_in=timedelta(hours=3))

    assert run.id not in [row_id for row_id, _ in _sweep(monkeypatch, db_session)["runs"]]


def test_legacy_messages_without_a_claim_token_never_query(
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run = _due_run(db_session, project, admin_user)
    client = _Client(cost=5)
    _patch_workers(monkeypatch, db_session, client)

    for _ in range(10):
        model_run_costs.reconcile_model_run_cost.fn(str(run.id))

    db_session.refresh(run)
    assert client.calls == 0
    assert run.cost_reconciliation_status == "pending"


def test_denied_cost_query_ends_as_terminal_error_and_is_never_dispatched(
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run = _due_run(db_session, project, admin_user)
    client = _Client(AzureMLRequestError("query tagged run cost", 401, "RBACAccessDenied"))
    _patch_workers(monkeypatch, db_session, client)

    [(_, token)] = _sweep(monkeypatch, db_session)["runs"]
    model_run_costs.reconcile_model_run_cost.fn(str(run.id), token)

    db_session.refresh(run)
    assert client.calls == 1
    assert run.cost_reconciliation_status == "error"
    assert run.cost_next_attempt_at is None
    state = run.provider_state["cost_reconciliation"]
    assert state["terminal_reason"] == "permanent_rejection"
    assert "RBACAccessDenied" in state["error"]
    assert _sweep(monkeypatch, db_session)["runs"] == []


def test_billed_run_reconciles_and_leaves_the_schedule(
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run = _due_run(db_session, project, admin_user)
    _patch_workers(monkeypatch, db_session, _Client(cost=1_250_000))

    [(_, token)] = _sweep(monkeypatch, db_session)["runs"]
    model_run_costs.reconcile_model_run_cost.fn(str(run.id), token)

    db_session.refresh(run)
    assert run.cost_reconciliation_status == "reconciled"
    assert run.actual_cost_microusd == 1_250_000
    assert run.cost_reconciled_at is not None
    assert run.cost_next_attempt_at is None


def test_a_lost_message_is_redispatched_once_its_claim_lapses(
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run = _due_run(db_session, project, admin_user)
    [(_, lost_token)] = _sweep(monkeypatch, db_session)["runs"]
    run.cost_next_attempt_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    db_session.add(run)
    db_session.commit()

    [(_, token)] = _sweep(monkeypatch, db_session)["runs"]
    client = _Client(cost=7)
    _patch_workers(monkeypatch, db_session, client)
    model_run_costs.reconcile_model_run_cost.fn(str(run.id), lost_token)
    assert client.calls == 0
    model_run_costs.reconcile_model_run_cost.fn(str(run.id), token)
    assert client.calls == 1


def test_deployment_throttled_query_keeps_a_single_schedule(
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    deployment = _due_deployment(db_session, project, admin_user)
    client = _Client(AzureMLRequestError("query tagged model deployment cost", 503, "busy"))
    _patch_workers(monkeypatch, db_session, client)

    [(_, token)] = _sweep(monkeypatch, db_session)["deployments"]
    for _ in range(10):
        model_deployment_costs.reconcile_model_deployment_cost.fn(str(deployment.id), token)

    db_session.refresh(deployment)
    assert client.calls == 1
    assert deployment.cost_reconciliation_status == "pending"
    assert deployment.cost_next_attempt_at is not None
    assert deployment.progress["cost_reconciliation"]["consecutive_failures"] == 1
    assert _sweep(monkeypatch, db_session)["deployments"] == []


def test_deployment_denied_cost_query_is_terminal(
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    deployment = _due_deployment(db_session, project, admin_user)
    _patch_workers(
        monkeypatch,
        db_session,
        _Client(AzureMLRequestError("query tagged model deployment cost", 403, "denied")),
    )

    [(_, token)] = _sweep(monkeypatch, db_session)["deployments"]
    model_deployment_costs.reconcile_model_deployment_cost.fn(str(deployment.id), token)

    db_session.refresh(deployment)
    assert deployment.cost_reconciliation_status == "error"
    assert deployment.cost_next_attempt_at is None
    assert deployment.progress["cost_reconciliation"]["terminal_reason"] == "permanent_rejection"
    assert _sweep(monkeypatch, db_session)["deployments"] == []


# --- migration 0650: legacy rows get a schedule instead of being stranded ---


class _SessionOp:
    def __init__(self, session: Session) -> None:
        self.session = session

    def execute(self, statement: Any) -> None:
        self.session.execute(text(statement) if isinstance(statement, str) else statement)


def _run_backfill(monkeypatch: pytest.MonkeyPatch, session: Session) -> None:
    migration = importlib.import_module(
        "backend.migrations.versions.0650_model_cost_reconciliation_schedule"
    )
    monkeypatch.setattr(migration, "op", _SessionOp(session))
    migration.backfill_schedule()
    session.commit()


def _legacy_run(
    session: Session, project: Project, actor: User, *, status: str, error: str | None
) -> ModelRun:
    run = _due_run(session, project, actor)
    run.cost_reconciliation_status = status
    run.cost_next_attempt_at = None
    run.cost_reconciliation_attempts = 22_050
    run.provider_state = {"cost_reconciliation": {"error": error}} if error else {}
    session.add(run)
    session.commit()
    return run


def test_backfill_reschedules_transient_errors_and_keeps_denials_terminal(
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    throttled = _legacy_run(
        db_session,
        project,
        admin_user,
        status="error",
        error="Azure ML query tagged run cost failed (429): Too many requests",
    )
    denied = _legacy_run(
        db_session,
        project,
        admin_user,
        status="error",
        error="Azure ML query tagged run cost failed (401): RBACAccessDenied",
    )
    waiting = _legacy_run(db_session, project, admin_user, status="pending", error=None)
    _run_backfill(monkeypatch, db_session)

    for row in (throttled, denied, waiting):
        db_session.refresh(row)
    within_the_hour = datetime.now(timezone.utc) + timedelta(hours=1)

    assert throttled.cost_reconciliation_status == "pending"
    assert throttled.cost_next_attempt_at is not None
    assert throttled.cost_next_attempt_at <= within_the_hour
    assert throttled.provider_state["cost_reconciliation"]["consecutive_failures"] == 0

    assert denied.cost_reconciliation_status == "error"
    assert denied.cost_next_attempt_at is None
    denied_state = denied.provider_state["cost_reconciliation"]
    assert denied_state["terminal_reason"] == "permanent_rejection"
    assert denied_state["error_status_code"] == 401

    assert waiting.cost_reconciliation_status == "pending"
    assert waiting.cost_next_attempt_at is not None
    assert waiting.cost_next_attempt_at <= within_the_hour


@pytest.mark.parametrize(("status_code", "expected_status"), [(403, "error"), (503, "pending")])
def test_backfill_classifies_legacy_deployment_errors(
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
    status_code: int,
    expected_status: str,
) -> None:
    deployment = _due_deployment(db_session, project, admin_user)
    deployment.cost_reconciliation_status = "error"
    deployment.cost_next_attempt_at = None
    deployment.progress = {
        "cost_reconciliation_error": (
            f"Azure ML query tagged model deployment cost failed ({status_code}): x"
        )
    }
    db_session.add(deployment)
    db_session.commit()

    _run_backfill(monkeypatch, db_session)

    db_session.refresh(deployment)
    state = deployment.progress["cost_reconciliation"]
    assert deployment.cost_reconciliation_status == expected_status
    if expected_status == "error":
        assert deployment.cost_next_attempt_at is None
        assert state["terminal_reason"] == "permanent_rejection"
        assert state["error_status_code"] == status_code
    else:
        assert deployment.cost_next_attempt_at is not None
        assert state["consecutive_failures"] == 0
