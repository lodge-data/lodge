"""A finalized training run records the runner's resolved algorithm on its version."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timezone
from typing import Any

import pytest
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.users import User
from backend.models.modeling.lifecycle import ModelAsset, ModelRun, ModelRunStatus, ModelVersion
from backend.models.projects.projects import Project
from backend.modules.modeling.contracts import ModelVersionRead
from backend.modules.modeling.finalization import ModelResultError, finalize_succeeded_run
from backend.tests.integration.modeling.test_model_prediction_finalization import _Staging
from backend.tests.integration.modeling.test_modeling_capacity import _profile, _run
from backend.tests.support.database_roles import owner_role
from backend.tests.support.model_inference_fixtures import capture_test_run
from backend.tests.support.model_inference_fixtures import model_actor as model_actor
from backend.workers.access_context import scheduler_access_scope

pytestmark = pytest.mark.integration

_SUMMARY = {
    "requested_algorithm": "auto",
    "algorithm": "gradient_boosting",
    "parameters": {"learning_rate": 0.1, "max_iter": 100, "random_seed": 42},
}


def _train_run(
    session: Session, project: Project, actor: User, staging: _Staging, extra: dict[str, Any]
) -> ModelRun:
    profile = _profile(tenant_id=project.tenant_id, actor_id=actor.id, name=str(uuid.uuid4()))
    model = ModelAsset(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"Churn {uuid.uuid4().hex[:6]}",
        task_type="classification",
        target_column="label",
        input_schema={"columns": []},
        output_schema={"columns": []},
        training_spec={"mode": "no_code", "algorithm": "auto"},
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
        status=ModelRunStatus.QUEUED.value,
        admitted_at=datetime.now(timezone.utc),
        reserved=1,
        actual=None,
    )
    capture_test_run(session, run)
    run.status, run.phase = ModelRunStatus.RUNNING.value, "provider_running"
    session.add(run)
    session.commit()
    prefix = f"runs/{run.id}/outputs"
    artifact = b"joblib-bytes"
    environment = b'{"scikit-learn":"1.7.1"}'
    staging.objects[f"{prefix}/model.joblib"] = artifact
    staging.objects[f"{prefix}/environment-lock.json"] = environment
    staging.objects[f"{prefix}/result-manifest.json"] = json.dumps(
        {
            "schema_version": 1,
            "status": "succeeded",
            "run_id": str(run.id),
            "model_id": str(model.id),
            "run_kind": "train",
            "artifact": {
                "filename": "model.joblib",
                "sha256": hashlib.sha256(artifact).hexdigest(),
                "size_bytes": len(artifact),
            },
            "environment_lock": {
                "filename": "environment-lock.json",
                "sha256": hashlib.sha256(environment).hexdigest(),
            },
            "metrics": {"accuracy": 0.9, "row_count": 10},
            "input_schema": {"columns": [{"name": "amount"}]},
            **extra,
        }
    ).encode()
    return run


def _finalize(session: Session, run: ModelRun, staging: _Staging) -> ModelVersion:
    with (
        tenant_scope(run.tenant_id),
        principal_scope(None),
        scheduler_access_scope(),
        owner_role(session),
    ):
        finalize_succeeded_run(session, run=run, staging=staging)  # type: ignore[arg-type]
    session.add(run)
    session.commit()
    version = session.get(ModelVersion, run.output_model_version_id)
    assert version is not None
    session.refresh(version)
    return version


def test_training_summary_is_recorded_on_the_version(
    db_session: Session, project: Project, admin_user: User
) -> None:
    staging = _Staging()
    run = _train_run(db_session, project, admin_user, staging, {"training": _SUMMARY})

    version = _finalize(db_session, run, staging)

    assert version.training_summary == _SUMMARY
    assert ModelVersionRead.model_validate(version).training_summary == _SUMMARY


def test_runner_without_a_training_summary_records_an_empty_one(
    db_session: Session, project: Project, admin_user: User
) -> None:
    staging = _Staging()
    run = _train_run(db_session, project, admin_user, staging, {})

    version = _finalize(db_session, run, staging)

    assert version.training_summary == {}


def test_malformed_training_summary_is_rejected(
    db_session: Session, project: Project, admin_user: User
) -> None:
    staging = _Staging()
    run = _train_run(db_session, project, admin_user, staging, {"training": "gradient_boosting"})

    with pytest.raises(ModelResultError, match="summary must be an object"):
        with tenant_scope(run.tenant_id):
            finalize_succeeded_run(db_session, run=run, staging=staging)  # type: ignore[arg-type]


def test_a_training_runs_per_iteration_history_becomes_step_metrics(
    db_session: Session, project: Project, admin_user: User
) -> None:
    from sqlmodel import select

    from backend.models.modeling.tracking import ModelRunMetric

    staging = _Staging()
    history = [
        {"name": "training_loss", "step": 0, "value": 0.9},
        {"name": "training_loss", "step": 1, "value": 0.4},
        {"name": "validation_score", "step": 1, "value": 0.7},
    ]
    run = _train_run(db_session, project, admin_user, staging, {"metric_history": history})

    _finalize(db_session, run, staging)

    stored = db_session.exec(select(ModelRunMetric).where(ModelRunMetric.run_id == run.id)).all()
    assert sorted((row.name, row.step, row.value) for row in stored) == sorted(
        (point["name"], point["step"], point["value"]) for point in history
    )
    assert "metric_history_error" not in run.provider_state


def test_a_malformed_history_never_fails_a_verified_training_run(
    db_session: Session, project: Project, admin_user: User
) -> None:
    from sqlmodel import select

    from backend.models.modeling.tracking import ModelRunMetric

    staging = _Staging()
    run = _train_run(
        db_session,
        project,
        admin_user,
        staging,
        {"metric_history": [{"name": "bad name", "step": 0, "value": 1.0}]},
    )

    version = _finalize(db_session, run, staging)

    assert version.state == "candidate"
    stored = db_session.exec(select(ModelRunMetric).where(ModelRunMetric.run_id == run.id)).all()
    assert stored == []
    assert "malformed" in run.provider_state["metric_history_error"]
