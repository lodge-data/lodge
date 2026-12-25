"""Lodge-hosted inference reserves its worst case and settles its share of the replica."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from sqlmodel import Session, select

from backend.models.access.users import User
from backend.models.modeling.serving import (
    ModelDeployment,
    ModelInferenceRequest,
    ModelServingProfile,
)
from backend.models.projects.projects import Project
from backend.models.tenants.tenants import Tenant
from backend.models.usage.admissions import UsageAdmission
from backend.modules.metering.compute_units import inference_compute_ms
from backend.modules.modeling import inference
from backend.modules.modeling.inference import ModelInferenceError
from backend.modules.modeling.inference_metering import INFERENCE_KIND, settle_stranded_inference
from backend.tests.integration.modeling.test_modeling_inference import _patch_storage_and_session
from backend.tests.support.model_inference_fixtures import _seed_ready_deployment
from backend.tests.support.model_inference_fixtures import model_actor as model_actor

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def control_sessions_use_the_test_session(db_session: Session) -> None:
    """Reservations commit in a control session; here it is the test's own session."""
    from backend.core.db.session import set_session_factory

    class _Bound:
        def __enter__(self) -> Session:
            return db_session

        def __exit__(self, *_: object) -> None:
            return None

    set_session_factory(lambda: _Bound())


def _inference_rows(session: Session, request_id: uuid.UUID) -> list[UsageAdmission]:
    return list(
        session.exec(
            select(UsageAdmission).where(
                UsageAdmission.details["inference_request_id"].astext == str(request_id),
                UsageAdmission.details["kind"].astext == INFERENCE_KIND,
            )
        ).all()
    )


def _answering_client(deployment: ModelDeployment) -> type:
    class _Client:
        def __init__(self, _config: Any) -> None:
            pass

        def predict(self, **kwargs: Any) -> tuple[dict[str, Any], str]:
            return (
                {
                    "request_id": kwargs["payload"]["request_id"],
                    "deployment_id": str(deployment.id),
                    "model_version_id": str(deployment.model_version_id),
                    "predictions": [{"prediction": "yes"}],
                    "telemetry": {"inference_ms": 3.0},
                },
                "azure-request",
            )

    return _Client


def _restore_settings(session: Session, tenant_id: uuid.UUID, settings_json: dict) -> None:
    session.rollback()
    session.get(Tenant, tenant_id).settings_json = settings_json
    session.commit()


def test_a_served_request_settles_its_measured_share_of_the_replica(
    request: pytest.FixtureRequest,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    deployment = _seed_ready_deployment(db_session, project=project, actor=admin_user)
    _patch_storage_and_session(monkeypatch, db_session)
    monkeypatch.setattr(inference, "AzureModelInferenceClient", _answering_client(deployment))
    tenant = db_session.get(Tenant, project.tenant_id)
    previous_settings = dict(tenant.settings_json or {})
    tenant.settings_json = {
        **previous_settings,
        "resources": {
            "allowances": [
                {"metric": "compute_ms", "limit": 3_600_000, "overage_usd_per_unit": 0.3}
            ]
        },
    }
    db_session.commit()
    request.addfinalizer(lambda: _restore_settings(db_session, tenant.id, previous_settings))
    profile = db_session.get(ModelServingProfile, deployment.serving_profile_id)

    admission = inference.admit_inference(
        db_session,
        deployment_id=deployment.id,
        actor_id=admin_user.id,
        idempotency_key="metered",
        rows=[{"value": 1.0}],
    )
    db_session.commit()
    reserved = _inference_rows(db_session, admission.request_id)
    assert reserved and all(row.actual is None for row in reserved)
    assert reserved[0].reserved == inference_compute_ms(
        profile, profile.request_timeout_seconds * 1000
    )

    inference.execute_inference(admission.request_id)

    db_session.expire_all()
    served = db_session.get(ModelInferenceRequest, admission.request_id)
    settled = _inference_rows(db_session, admission.request_id)
    assert {row.status for row in settled} == {"completed"}
    assert {row.actual for row in settled} == {inference_compute_ms(profile, served.latency_ms)}
    assert {row.tenant_id for row in settled} >= {project.tenant_id}


def test_a_restricted_workspace_is_refused_inference_with_402(
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    deployment = _seed_ready_deployment(db_session, project=project, actor=admin_user)
    _patch_storage_and_session(monkeypatch, db_session)
    tenant = db_session.get(Tenant, project.tenant_id)
    tenant.billing_state = "restricted"
    db_session.commit()
    try:
        with pytest.raises(ModelInferenceError) as refused:
            inference.admit_inference(
                db_session,
                deployment_id=deployment.id,
                actor_id=admin_user.id,
                idempotency_key="refused",
                rows=[{"value": 1.0}],
            )
        assert refused.value.status_code == 402
    finally:
        db_session.rollback()
        tenant = db_session.get(Tenant, project.tenant_id)
        tenant.billing_state = "active"
        db_session.commit()


def test_stranded_reservations_settle_from_what_is_known(db_session: Session) -> None:
    now = datetime.now(timezone.utc)
    vanished = UsageAdmission(
        tenant_id=None,
        operation_id=uuid.uuid4(),
        metric="compute_ms",
        reserved=50_000,
        status="reserved",
        payer="lodge",
        started_at=now - timedelta(hours=2),
        details={"kind": INFERENCE_KIND, "inference_request_id": str(uuid.uuid4())},
    )
    recent = UsageAdmission(
        tenant_id=None,
        operation_id=uuid.uuid4(),
        metric="compute_ms",
        reserved=50_000,
        status="reserved",
        payer="lodge",
        started_at=now - timedelta(minutes=1),
        details={"kind": INFERENCE_KIND, "inference_request_id": str(uuid.uuid4())},
    )
    db_session.add_all([vanished, recent])
    db_session.flush()

    settle_stranded_inference(db_session, now=now)

    db_session.refresh(vanished)
    db_session.refresh(recent)
    # Its admission rolled back, so the request never ran.
    assert vanished.actual == 0 and vanished.status == "failed"
    assert recent.actual is None
