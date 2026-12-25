"""Recorded global deployments retain cleanup without permitting new global serving."""

import uuid
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from sqlmodel import select

from backend.config import settings
from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import get_tenant_id, tenant_scope
from backend.models.base import utcnow
from backend.models.modeling.lifecycle import ModelAsset, ModelRelease, ModelVersion
from backend.models.modeling.serving import (
    ModelDeployment,
    ModelInferencePolicy,
    ModelServingProfile,
)
from backend.models.projects.projects import Project
from backend.models.usage.admissions import UsageAdmission
from backend.modules.modeling.deployments import ModelDeploymentError, _serving_manifest
from backend.tests.integration.access.test_model_deployment_dispatch_tenant import _capture_offers
from backend.tests.integration.modeling.test_modeling_deployment_workers import (
    _claim,
    _patch_worker_session,
)
from backend.tests.support.database_roles import owner_role
from backend.tests.support.model_inference_fixtures import model_actor as model_actor
from backend.workers import model_deployments, resource_metering
from backend.workers.access_context import scheduler_access_scope

pytestmark = pytest.mark.integration


@pytest.fixture
def global_deployment(db_session, admin_user):
    # Historical global metadata carries no new serving or input-authority receipt.
    with tenant_scope(None), owner_role(db_session):
        project = Project(name="Global serving cleanup", tenant_id=None, owner_id=admin_user.id)
        db_session.add(project)
        db_session.flush()
        model = ModelAsset(
            tenant_id=None,
            project_id=project.id,
            name="Global cleanup model",
            task_type="classification",
            target_column="label",
            input_schema={},
            output_schema={},
            training_spec={},
            release_policy={},
            created_by=admin_user.id,
            updated_by=admin_user.id,
        )
        db_session.add(model)
        db_session.flush()
        version = ModelVersion(
            tenant_id=None,
            project_id=project.id,
            model_id=model.id,
            version=1,
            source_kind="uploaded_artifact",
            state="approved",
            artifact_key="legacy/artifact",
            artifact_sha256="a" * 64,
            artifact_size_bytes=1,
            manifest_key="legacy/manifest",
            manifest_sha256="b" * 64,
            input_schema={},
            output_schema={},
            metrics_summary={},
            created_by=admin_user.id,
            approved_by=admin_user.id,
            approved_at=utcnow(),
            approval_note="Recorded global uploaded artifact",
        )
        profile = ModelServingProfile(
            tenant_id=None,
            name="global-cleanup-profile",
            display_name="Global cleanup",
            region="centralus",
            cpu_millicores=500,
            memory_mib=1024,
            created_by=admin_user.id,
        )
        db_session.add_all([version, profile])
        db_session.flush()
        release = ModelRelease(
            tenant_id=None,
            project_id=project.id,
            model_id=model.id,
            model_version_id=version.id,
            channel="production",
            released_by=admin_user.id,
            released_at=utcnow(),
        )
        policy = ModelInferencePolicy(
            tenant_id=None,
            project_id=project.id,
            monthly_budget_microusd=0,
            per_request_limit_microusd=0,
            allowed_profile_ids=[str(profile.id)],
            allowed_regions=["centralus"],
            updated_by=admin_user.id,
        )
        db_session.add_all([release, policy])
        db_session.flush()
        deployment = ModelDeployment(
            tenant_id=None,
            project_id=project.id,
            model_id=model.id,
            model_version_id=version.id,
            model_release_id=release.id,
            serving_profile_id=profile.id,
            inference_policy_id=policy.id,
            channel="production",
            status="ready",
            provider_app_name="legacy-global-cleanup",
            region="centralus",
            max_replicas=1,
            serving_manifest_key="legacy/serving",
            serving_manifest_sha256="c" * 64,
            requested_by=admin_user.id,
        )
        db_session.add(deployment)
        db_session.flush()
        db_session.commit()
    assert project.tenant_id is None and deployment.tenant_id is None
    return deployment


def test_recorded_null_stop_overrides_foreign_ambient_and_settles_deployment_usage(
    db_session, global_deployment, monkeypatch
):
    deployment = global_deployment
    deployment.status = "stopping"
    db_session.add(deployment)
    token = _claim(db_session, deployment)
    messages, enqueue_tenants = _capture_offers(monkeypatch)
    with (
        owner_role(db_session),
        principal_scope(None),
        scheduler_access_scope(),
        tenant_scope(uuid.UUID(int=42)),
    ):
        model_deployments.send_model_deployment_message(deployment.id, "stopping", token)
        assert get_tenant_id() == uuid.UUID(int=42)
    assert len(messages) == 1
    assert messages[0].options["tenant_id"] is None
    assert enqueue_tenants == [None]
    _patch_worker_session(monkeypatch, db_session)
    monkeypatch.setattr(settings, "metering_enabled", True)
    monkeypatch.setattr(settings, "deployment_resource_limits", {"allowances": []})

    @contextmanager
    def control_session():
        with owner_role(db_session):
            yield db_session

    monkeypatch.setattr(resource_metering, "get_control_session", control_session)
    wall, cpu = iter([1_000_000_000, 1_017_000_000]), iter([2_000_000_000, 2_004_000_000])
    monkeypatch.setattr(
        resource_metering,
        "time",
        SimpleNamespace(monotonic_ns=lambda: next(wall), thread_time_ns=lambda: next(cpu)),
    )
    provider = Mock()
    provider.get_app_or_none.return_value = None
    monkeypatch.setattr(model_deployments, "_client", lambda: provider)
    middleware, broker = resource_metering.ResourceMeteringMiddleware(), Mock()
    middleware.before_process_message(broker, messages[0])
    admitted = list(middleware._current.reservations)
    model_deployments.stop_model_deployment.fn(*messages[0].args)
    middleware.after_process_message(broker, messages[0])
    db_session.refresh(deployment)
    assert deployment.status == "stopped" and deployment.tenant_id is None
    provider.delete_app.assert_called_once_with(deployment.provider_app_name)
    broker.enqueue.assert_not_called()
    rows = db_session.exec(
        select(UsageAdmission).where(UsageAdmission.id.in_([row[0] for row in admitted]))
    ).all()
    assert len(rows) == 2
    assert all(row.tenant_id is None and row.status == "completed" for row in rows)
    assert {row.metric: row.actual for row in rows} == {"compute_ms": 17, "cpu_ms": 4}


def test_current_manifest_creation_and_provisioning_refuse_null_before_provider(
    db_session, global_deployment, monkeypatch
):
    deployment = global_deployment
    with pytest.raises(ModelDeploymentError) as error:
        _serving_manifest(
            deployment_id=deployment.id,
            model=db_session.get(ModelAsset, deployment.model_id),
            release=db_session.get(ModelRelease, deployment.model_release_id),
            version=db_session.get(ModelVersion, deployment.model_version_id),
        )
    assert error.value.code == "serving_tenant_missing" and error.value.status_code == 409
    deployment.status = "queued"
    db_session.add(deployment)
    token = _claim(db_session, deployment)
    _patch_worker_session(monkeypatch, db_session)
    provider_factory = Mock()
    monkeypatch.setattr(model_deployments, "_client", provider_factory)
    model_deployments.provision_model_deployment.fn(str(deployment.id), token)
    db_session.refresh(deployment)
    provider_factory.assert_not_called()
    assert deployment.status == "stopping"
    # Legacy cleanup metadata is not new inference authority or a source receipt.
    assert deployment.terminal_error_code == "model_content_unavailable"
    assert deployment.terminal_error_message
