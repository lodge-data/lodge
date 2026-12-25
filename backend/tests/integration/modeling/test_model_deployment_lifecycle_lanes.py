"""Deployment lifecycle work stops multiplying, and in-flight rows survive the migration.

A deployment waiting for its Container App used to re-enqueue itself every 10
seconds without writing the row, so every recovery sweep added another chain.
Shared fixtures live in ``test_model_lifecycle_lanes``.
"""

from __future__ import annotations

import importlib
import uuid
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.base import utcnow
from backend.models.modeling.lifecycle import ModelRunStatus
from backend.models.projects.projects import Project
from backend.modules.modeling.azure_container_apps import AzureContainerAppsRequestError
from backend.modules.modeling.deployments import request_model_deployment_stop
from backend.tests.integration.modeling.test_model_lifecycle_lanes import (
    _Apps,
    _deployment,
    _patch_workers,
    _running_run,
    _seconds_until,
    _sweep,
)
from backend.tests.integration.modeling.test_model_run_provider_reconciliation import _seed_run
from backend.tests.support.model_inference_fixtures import model_actor as model_actor
from backend.workers import model_deployments, modeling

pytestmark = pytest.mark.integration


# --- message routing ---


@pytest.mark.parametrize(
    ("module", "send", "status", "actor_name"),
    [
        (modeling, "send_model_run_message", "queued", "submit_model_run"),
        (modeling, "send_model_run_message", "running", "reconcile_model_run"),
        (
            model_deployments,
            "send_model_deployment_message",
            "queued",
            "provision_model_deployment",
        ),
        (
            model_deployments,
            "send_model_deployment_message",
            "provisioning",
            "reconcile_model_deployment",
        ),
        (model_deployments, "send_model_deployment_message", "stopping", "stop_model_deployment"),
    ],
)
def test_a_message_carries_its_token_to_the_actor_its_status_needs(
    monkeypatch: pytest.MonkeyPatch, module: Any, send: str, status: str, actor_name: str
) -> None:
    row_id = uuid.uuid4()
    tenant_id = uuid.uuid4()
    if module is model_deployments:
        monkeypatch.setattr(module, "deployment_tenant_id", lambda _: tenant_id)
    sent: list[tuple[str, dict[str, Any]]] = []
    for name in (
        "submit_model_run",
        "reconcile_model_run",
        "provision_model_deployment",
        "reconcile_model_deployment",
        "stop_model_deployment",
    ):
        if hasattr(module, name):
            monkeypatch.setattr(
                getattr(module, name),
                "send_with_options",
                lambda name=name, **options: sent.append((name, options)),
            )

    getattr(module, send)(row_id, status, "dtoken", delay_seconds=12.5)
    getattr(module, send)(row_id, status, "dtoken")

    tenant = {"tenant_id": str(tenant_id)} if module is model_deployments else {}
    assert sent == [
        (actor_name, {"args": (str(row_id), "dtoken"), "delay": 12_500, **tenant}),
        (actor_name, {"args": (str(row_id), "dtoken"), "delay": None, **tenant}),
    ]


# --- deployment lifecycle lane ---


def test_waiting_for_the_container_app_schedules_one_poll_instead_of_a_chain(
    db_session: Session, project: Project, admin_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    deployment = _deployment(
        db_session,
        project,
        admin_user,
        status="provisioning",
        phase="waiting_for_provider_creation",
    )
    apps = _Apps(app=None)
    successors = _patch_workers(monkeypatch, db_session, apps)

    [(_, status, token)] = _sweep(monkeypatch, db_session)["deployments"]
    assert status == "provisioning"
    for _ in range(10):
        model_deployments.reconcile_model_deployment.fn(str(deployment.id), token)

    db_session.refresh(deployment)
    assert apps.gets == 1
    assert deployment.progress["reconcile_failures"] == 1
    [(_, _, successor_token, delay)] = successors["deployments"]
    assert successor_token == deployment.lifecycle_claim_token
    poll = modeling.settings.model_serving_poll_interval_seconds
    assert poll / 2 - 1 <= delay <= poll
    assert _sweep(monkeypatch, db_session)["deployments"] == []


def test_a_container_app_that_never_appears_fails_into_cleanup(
    db_session: Session, project: Project, admin_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    limit = modeling.settings.model_serving_reconcile_max_failures
    deployment = _deployment(
        db_session,
        project,
        admin_user,
        status="provisioning",
        phase="waiting_for_provider_creation",
        progress={"reconcile_failures": limit - 1},
        lifecycle_claim_token="dispatch",
    )
    successors = _patch_workers(monkeypatch, db_session, _Apps(app=None))

    model_deployments.reconcile_model_deployment.fn(str(deployment.id), "dispatch")

    db_session.refresh(deployment)
    assert deployment.status == "stopping"
    assert deployment.terminal_error_code == "azure_container_app_reconciliation_failed"
    assert successors["deployments"] == [
        (deployment.id, "stopping", deployment.lifecycle_claim_token, 0)
    ]


def test_a_denied_deletion_ends_the_stop_failed_and_visible(
    db_session: Session, project: Project, admin_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    deployment = _deployment(
        db_session, project, admin_user, status="stopping", lifecycle_claim_token="dispatch"
    )
    denied = AzureContainerAppsRequestError("delete app", 403, "AuthorizationFailed")
    apps = _Apps(app={"properties": {}}, delete_error=denied)
    _patch_workers(monkeypatch, db_session, apps)

    model_deployments.stop_model_deployment.fn(str(deployment.id), "dispatch")
    model_deployments.stop_model_deployment.fn(str(deployment.id), "dispatch")  # duplicate

    db_session.refresh(deployment)
    assert apps.deletes == 1
    assert deployment.status == "failed"
    assert deployment.phase == "stop_failed"
    assert deployment.terminal_error_code == "azure_container_app_stop_failed"
    assert "AuthorizationFailed" in (deployment.terminal_error_message or "")
    assert deployment.lifecycle_next_at is None
    assert _sweep(monkeypatch, db_session)["deployments"] == []


def test_an_unfinished_deletion_is_bounded(
    db_session: Session, project: Project, admin_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    limit = modeling.settings.model_serving_stop_max_failures
    deployment = _deployment(
        db_session,
        project,
        admin_user,
        status="stopping",
        progress={"stop_failures": limit - 1},
        lifecycle_claim_token="dispatch",
    )
    _patch_workers(monkeypatch, db_session, _Apps(app={"properties": {}}))

    model_deployments.stop_model_deployment.fn(str(deployment.id), "dispatch")

    db_session.refresh(deployment)
    assert deployment.status == "failed"
    assert deployment.phase == "stop_failed"
    assert "may still exist" in (deployment.terminal_error_message or "")


def test_a_stop_reaching_a_held_provisioning_deployment_hands_it_to_the_stop_lane(
    db_session: Session, project: Project, admin_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    deployment = _deployment(
        db_session,
        project,
        admin_user,
        status="provisioning",
        phase="waiting_for_provider",
        lifecycle_claim_token="x-running",
        lifecycle_next_at=utcnow() + timedelta(minutes=5),
    )
    request_model_deployment_stop(db_session, deployment=deployment, actor_id=admin_user.id)
    db_session.commit()
    assert deployment.lifecycle_claim_token == "x-running"  # the running attempt keeps it
    apps = _Apps(app={"properties": {"provisioningState": "Succeeded"}})
    successors = _patch_workers(monkeypatch, db_session, apps)

    model_deployments.reconcile_model_deployment.fn(str(deployment.id), "x-running")

    db_session.refresh(deployment)
    assert apps.gets == 0
    # The stop goes out at once, not on the next sweep.
    assert successors["deployments"] == [
        (deployment.id, "stopping", deployment.lifecycle_claim_token, 0)
    ]


def test_stopping_a_ready_deployment_dispatches_the_stop_at_once(
    db_session: Session, project: Project, admin_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    deployment = _deployment(db_session, project, admin_user, lifecycle_next_at=None)
    sent = _patch_workers(monkeypatch, db_session, _Apps())["deployments"]

    request_model_deployment_stop(db_session, deployment=deployment, actor_id=admin_user.id)
    db_session.commit()
    assert model_deployments.dispatch_model_deployment(deployment.id) is True

    db_session.refresh(deployment)
    assert sent == [(deployment.id, "stopping", deployment.lifecycle_claim_token, 0)]


def test_deployment_messages_queued_before_claims_existed_are_dropped(
    db_session: Session, project: Project, admin_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    apps = _Apps(app=None)
    _patch_workers(monkeypatch, db_session, apps)
    for status, actor in (
        ("queued", model_deployments.provision_model_deployment),
        ("provisioning", model_deployments.reconcile_model_deployment),
        ("stopping", model_deployments.stop_model_deployment),
    ):
        deployment = _deployment(db_session, project, admin_user, status=status)
        actor.fn(str(deployment.id))
        db_session.refresh(deployment)
        assert deployment.status == status
    assert apps.gets == 0
    assert apps.deletes == 0


# --- migration 0654: in-flight rows are handed to the claim dispatcher ---


class _SessionOp:
    def __init__(self, session: Session) -> None:
        self.session = session

    def execute(self, statement: Any) -> None:
        self.session.execute(text(statement) if isinstance(statement, str) else statement)


def test_backfill_schedules_in_flight_rows_and_restarts_the_failure_count(
    db_session: Session, project: Project, admin_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    active = _running_run(
        db_session,
        project,
        admin_user,
        lifecycle_next_at=None,
        progress={"reconcile_failures": 412, "message": "Azure state check pending"},
    )
    finished = _seed_run(
        db_session, project=project, actor=admin_user, status=ModelRunStatus.SUCCEEDED.value
    )
    stopping = _deployment(db_session, project, admin_user, status="stopping")
    ready = _deployment(db_session, project, admin_user, lifecycle_next_at=None)
    migration = importlib.import_module("backend.migrations.versions.0654_model_lifecycle_schedule")
    monkeypatch.setattr(migration, "op", _SessionOp(db_session))

    migration.backfill_schedule()
    db_session.commit()

    for row in (active, finished, stopping, ready):
        db_session.refresh(row)
    for row in (active, stopping):
        assert 0 <= _seconds_until(row.lifecycle_next_at) + 1 <= 5 * 60 + 1
    assert active.progress["reconcile_failures"] == 0
    assert active.progress["message"] == "Azure state check pending"
    assert finished.lifecycle_next_at is None
    assert ready.lifecycle_next_at is None
