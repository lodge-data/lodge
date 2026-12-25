"""Azure model deployment reconciliation and cleanup integration tests."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Iterator

import pytest
from sqlmodel import Session, select

from backend.models.access.users import User
from backend.models.modeling.serving import ModelDeployment, ModelDeploymentTelemetrySample
from backend.models.projects.projects import Project
from backend.modules.modeling.lifecycle_lanes import SUCCESSOR_GRACE_SECONDS
from backend.tests.integration.modeling.test_modeling_inference import _seed_ready_deployment
from backend.tests.support.model_inference_fixtures import model_actor as model_actor
from backend.workers import model_deployments

pytestmark = pytest.mark.integration


def _patch_worker_session(
    monkeypatch: pytest.MonkeyPatch,
    db_session: Session,
) -> list[tuple[object, str | None, str, float]]:
    @contextmanager
    def same_session() -> Iterator[Session]:
        # Like a real worker session, closing discards whatever was not committed.
        try:
            yield db_session
        finally:
            db_session.rollback()

    monkeypatch.setattr(model_deployments.runtime, "get_session", same_session)
    sent: list[tuple[object, str | None, str, float]] = []
    monkeypatch.setattr(
        model_deployments,
        "send_model_deployment_message",
        lambda row_id, status, token, *, delay_seconds=0: sent.append(
            (row_id, status, token, delay_seconds)
        ),
    )
    return sent


def _claim(session: Session, deployment: ModelDeployment, token: str = "dispatch") -> str:
    """Record the claim token a dispatcher would have put on the deployment."""

    deployment.lifecycle_claim_token = token
    session.add(deployment)
    session.commit()
    return token


def _assert_successor(
    deployment: ModelDeployment,
    sent: list[tuple[object, str | None, str, float]],
    low: float,
    high: float,
) -> None:
    """Handed to one successor carrying the new token; the sweep waits a grace window more."""

    assert len(sent) == 1, sent
    row_id, _, token, delay = sent[0]
    assert row_id == deployment.id
    assert token == deployment.lifecycle_claim_token
    assert low - 1 <= delay <= high + 1, delay
    assert deployment.lifecycle_next_at is not None
    wait = (deployment.lifecycle_next_at - datetime.now(timezone.utc)).total_seconds()
    assert delay + SUCCESSOR_GRACE_SECONDS - 5 <= wait <= delay + SUCCESSOR_GRACE_SECONDS + 1


def test_reconcile_persists_ready_state_and_complete_provider_telemetry(
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    deployment = _seed_ready_deployment(db_session, project=project, actor=admin_user)
    deployment.status = "provisioning"
    deployment.phase = "waiting_for_provider"
    deployment.provider_fqdn = None
    db_session.add(deployment)
    db_session.commit()
    sent = _patch_worker_session(monkeypatch, db_session)
    provider = {
        "id": "/subscriptions/sub/resourceGroups/rg/providers/Microsoft.App/containerApps/app",
        "properties": {
            "provisioningState": "Succeeded",
            "configuration": {"ingress": {"fqdn": "model.azurecontainerapps.io"}},
            "complete_observation": {"revision": "sha256:abc", "replicas": 0},
        },
    }

    class _Client:
        def get_app_or_none(self, _name: str) -> dict[str, object]:
            return provider

    monkeypatch.setattr(model_deployments, "_client", lambda: _Client())
    monkeypatch.setattr(
        model_deployments,
        "probe_model_health",
        lambda _fqdn: {
            "status": "ready",
            "model_version_id": str(deployment.model_version_id),
            "runtime": "builtin_tabular",
        },
    )

    model_deployments.reconcile_model_deployment.fn(
        str(deployment.id), _claim(db_session, deployment)
    )

    db_session.refresh(deployment)
    assert deployment.status == "ready"
    assert deployment.lifecycle_next_at is None
    assert deployment.lifecycle_claim_token is None
    assert sent == []  # ready: nothing left to poll
    assert deployment.provider_fqdn == "model.azurecontainerapps.io"
    assert "provider_state" not in deployment.progress
    sample = db_session.exec(
        select(ModelDeploymentTelemetrySample).where(
            ModelDeploymentTelemetrySample.deployment_id == deployment.id
        )
    ).one()
    assert sample.metrics["provider_state"] == provider


def test_reconcile_waits_for_creation_before_configuring_auth(
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    deployment = _seed_ready_deployment(db_session, project=project, actor=admin_user)
    deployment.status = "provisioning"
    deployment.phase = "waiting_for_provider_creation"
    db_session.add(deployment)
    db_session.commit()
    sent = _patch_worker_session(monkeypatch, db_session)
    configured: list[str] = []

    class _Client:
        def get_app_or_none(self, _name: str) -> dict[str, object]:
            return {"properties": {"provisioningState": "Succeeded"}}

        def configure_auth(self, app_name: str) -> None:
            configured.append(app_name)

    monkeypatch.setattr(model_deployments, "_client", lambda: _Client())

    model_deployments.reconcile_model_deployment.fn(
        str(deployment.id), _claim(db_session, deployment)
    )

    db_session.refresh(deployment)
    assert configured == [deployment.provider_app_name]
    assert deployment.phase == "waiting_for_provider"
    poll = model_deployments.settings.model_serving_poll_interval_seconds
    _assert_successor(deployment, sent, poll, poll)


def test_stop_retries_until_absent_then_records_terminal_cleanup(
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    deployment = _seed_ready_deployment(db_session, project=project, actor=admin_user)
    deployment.status = "stopping"
    db_session.add(deployment)
    db_session.commit()
    sent = _patch_worker_session(monkeypatch, db_session)
    checks = iter([{"properties": {"provisioningState": "Deleting"}}, None])

    class _Client:
        def delete_app(self, _name: str) -> None:
            return None

        def get_app_or_none(self, _name: str) -> dict[str, object] | None:
            return next(checks)

    monkeypatch.setattr(model_deployments, "_client", lambda: _Client())

    model_deployments.stop_model_deployment.fn(str(deployment.id), _claim(db_session, deployment))
    db_session.refresh(deployment)
    assert deployment.status == "stopping"
    assert deployment.progress["stop_failures"] == 1
    poll = model_deployments.settings.model_serving_poll_interval_seconds
    _assert_successor(deployment, sent, poll / 2, poll)
    sent.clear()

    model_deployments.stop_model_deployment.fn(
        str(deployment.id), _claim(db_session, deployment, "second-dispatch")
    )
    db_session.refresh(deployment)
    assert deployment.status == "stopped"
    assert sent == []
    assert deployment.lifecycle_next_at is None
    assert deployment.lifecycle_claim_token is None
    assert deployment.phase == "stopped"
    assert deployment.stopped_at is not None
    assert deployment.cost_reconciliation_status == "pending"
    assert deployment.cost_next_attempt_at == deployment.stopped_at + timedelta(
        seconds=model_deployments.settings.model_azure_cost_initial_delay_seconds
    )
