"""Batch predictions publish into one stable table per (model version, input, branch)."""

from __future__ import annotations

import hashlib
import io
import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Callable

import pandas as pd
import pytest
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.tables.ingestion.core import create_table_from_dataframe
from backend.models.access.users import User
from backend.models.assets.edges import AssetEdge
from backend.models.modeling.lifecycle import (
    ModelAsset,
    ModelRun,
    ModelRunStatus,
    ModelVersion,
)
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.transactions import DataTableTransaction
from backend.modules.modeling.finalization import ModelResultError, finalize_succeeded_run
from backend.modules.modeling.snapshot_access import capture_version
from backend.tests.integration.modeling.test_model_run_provider_reconciliation import _patch_session
from backend.tests.support.database_roles import owner_role
from backend.tests.support.model_inference_fixtures import (
    _seed_ready_deployment,
    capture_test_run,
)
from backend.tests.support.model_inference_fixtures import (
    model_actor as model_actor,
)
from backend.workers import modeling
from backend.workers.access_context import scheduler_access_scope

pytestmark = pytest.mark.integration


class _Staging:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}

    def get(self, key: str) -> bytes:
        return self.objects[key]

    def download_to(self, key: str, fh: io.IOBase) -> None:
        fh.write(self.objects[key])


def _seed_model(session: Session, project: Project, actor: User) -> tuple[ModelAsset, ModelVersion]:
    deployment = _seed_ready_deployment(session, project=project, actor=actor)
    return (
        session.get(ModelAsset, deployment.model_id),
        session.get(ModelVersion, deployment.model_version_id),
    )


def _input_table(session: Session, project: Project, name: str) -> DataTable:
    return create_table_from_dataframe(
        session,
        project.id,
        display_name=name,
        df=pd.DataFrame({"hour": [1, 2, 3]}),
        source_filename=f"{name}.csv",
    )


def _predict_run(
    session: Session,
    *,
    model: ModelAsset,
    version: ModelVersion,
    table: DataTable,
    actor: User,
    staging: _Staging,
    scores: list[float],
) -> ModelRun:
    run_id = uuid.uuid4()
    run = ModelRun(
        id=run_id,
        tenant_id=model.tenant_id,
        project_id=model.project_id,
        project_branch_id=None,
        model_id=model.id,
        run_kind="batch_predict",
        status=ModelRunStatus.QUEUED.value,
        phase="admitted",
        progress={},
        compute_profile_id=session.get(ModelRun, version.training_run_id).compute_profile_id,  # type: ignore[union-attr]
        requested_instances=1,
        max_runtime_seconds=3600,
        provider="azure_ml_serverless",
        input_bindings=[
            {
                "role": "prediction",
                "table_id": str(table.id),
                "transaction_id": str(table.live_transaction_id),
            }
        ],
        run_spec={},
        input_manifest_key=f"models/runs/{run_id}/input.json",
        input_manifest_sha256="a" * 64,
        output_prefix=f"models/runs/{run_id}/outputs",
        reserved_cost_microusd=1,
        accrued_cost_microusd=0,
        cost_reconciliation_status="reserved",
        requested_by=actor.id,
        admitted_at=datetime.now(timezone.utc),
        source_model_version_id=version.id,
        provider_state={},
    )
    capture_test_run(session, run)
    run.status, run.phase = "running", "provider_running"
    session.add(run)
    session.commit()
    buffer = io.BytesIO()
    pd.DataFrame({"hour": [1, 2, 3][: len(scores)], "score": scores}).to_parquet(buffer)
    parquet = buffer.getvalue()
    prefix = f"runs/{run_id}/outputs"
    staging.objects[f"{prefix}/predictions.parquet"] = parquet
    staging.objects[f"{prefix}/result-manifest.json"] = json.dumps(
        {
            "schema_version": 1,
            "status": "succeeded",
            "run_id": str(run_id),
            "model_id": str(model.id),
            "run_kind": "batch_predict",
            "predictions": {
                "filename": "predictions.parquet",
                "sha256": hashlib.sha256(parquet).hexdigest(),
                "size_bytes": len(parquet),
                "row_count": len(scores),
                "columns": ["hour", "score"],
            },
        }
    ).encode()
    return run


def _finalize(session: Session, run: ModelRun, staging: _Staging) -> None:
    with (
        tenant_scope(run.tenant_id),
        principal_scope(None),
        scheduler_access_scope(),
        owner_role(session),
    ):
        finalize_succeeded_run(session, run=run, staging=staging)  # type: ignore[arg-type]
    session.add(run)
    session.commit()
    session.refresh(run)


def test_repeat_predictions_replace_one_stable_table_per_input(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    model, version = _seed_model(db_session, project, admin_user)
    scoring = _input_table(db_session, project, f"scoring_{uuid.uuid4().hex[:6]}")
    evaluation = _input_table(db_session, project, f"eval_{uuid.uuid4().hex[:6]}")
    # A table already holding the legacy name-derived identifier must not
    # collide with (or be captured by) the stable prediction table.
    legacy = create_table_from_dataframe(
        db_session,
        project.id,
        display_name=f"{model.name} predictions",
        df=pd.DataFrame({"score": [0.5]}),
        source_filename="legacy.parquet",
    )
    staging = _Staging()

    def publish(table: DataTable, scores: list[float]) -> ModelRun:
        run = _predict_run(
            db_session,
            model=model,
            version=version,
            table=table,
            actor=admin_user,
            staging=staging,
            scores=scores,
        )
        _finalize(db_session, run, staging)
        return run

    first = publish(scoring, [0.1, 0.2, 0.3])
    second = publish(scoring, [0.7, 0.8])
    other = publish(evaluation, [0.4])

    assert first.output_datatable_id == second.output_datatable_id
    assert first.output_datatable_id not in {legacy.id, other.output_datatable_id}
    output = db_session.get(DataTable, second.output_datatable_id)
    assert output is not None
    db_session.refresh(output)
    assert output.row_count == 2
    assert output.display_name == f"{model.name} v1 predictions ({scoring.display_name})"
    transactions = db_session.exec(
        select(DataTableTransaction)
        .where(DataTableTransaction.datatable_id == output.id)
        .order_by(col(DataTableTransaction.committed_at))
    ).all()
    assert [tx.id for tx in transactions] == [
        uuid.UUID(first.provider_state["prediction_transaction_id"]),
        uuid.UUID(second.provider_state["prediction_transaction_id"]),
    ]
    assert output.live_transaction_id == transactions[-1].id
    assert str(second.id) in (transactions[-1].message or "")
    assert str(version.id) in (transactions[-1].message or "")
    assert second.result_manifest_key is not None

    produced = db_session.exec(
        select(AssetEdge).where(
            AssetEdge.downstream_id == output.id,
            AssetEdge.upstream_id == model.id,
        )
    ).all()
    assert {edge.edge_metadata["model_run_id"] for edge in produced} == {
        str(first.id),
        str(second.id),
    }
    assert {edge.edge_metadata["model_version_id"] for edge in produced} == {str(version.id)}


def test_new_model_version_does_not_replace_prior_prediction_source(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    model, version = _seed_model(db_session, project, admin_user)
    scoring = _input_table(db_session, project, f"scoring_{uuid.uuid4().hex[:6]}")
    staging = _Staging()
    first = _predict_run(
        db_session,
        model=model,
        version=version,
        table=scoring,
        actor=admin_user,
        staging=staging,
        scores=[0.1, 0.2, 0.3],
    )
    _finalize(db_session, first, staging)
    first_transaction = first.provider_state["prediction_transaction_id"]
    original_training = db_session.get(ModelRun, version.training_run_id)
    assert original_training is not None
    training = ModelRun.model_validate(
        {
            **original_training.model_dump(),
            "id": uuid.uuid4(),
            "status": "queued",
            "phase": "admitted",
            "completed_at": None,
        }
    )
    capture_test_run(db_session, training)
    training.status, training.phase = "succeeded", "completed"
    training.completed_at = datetime.now(timezone.utc)
    db_session.add(training)
    db_session.flush()
    db_session.refresh(version)
    next_version = ModelVersion.model_validate(
        {
            **version.model_dump(),
            "id": uuid.uuid4(),
            "version": 2,
            "training_run_id": training.id,
        }
    )
    db_session.add(next_version)
    db_session.flush()
    capture_version(db_session, next_version)
    db_session.commit()
    second = _predict_run(
        db_session,
        model=model,
        version=next_version,
        table=scoring,
        actor=admin_user,
        staging=staging,
        scores=[0.8],
    )
    _finalize(db_session, second, staging)
    assert first.output_datatable_id != second.output_datatable_id
    original = db_session.get(DataTable, first.output_datatable_id)
    assert original is not None
    db_session.refresh(original)
    assert original.row_count == 3
    assert str(original.live_transaction_id) == first_transaction
    replacement = db_session.get(DataTable, second.output_datatable_id)
    assert replacement is not None and replacement.row_count == 1
    assert replacement.live_transaction_id != original.live_transaction_id
    assert replacement.display_name == f"{model.name} v2 predictions ({scoring.display_name})"


@pytest.mark.parametrize("invalid_version", ["missing", "another_model"])
def test_prediction_output_rejects_missing_or_foreign_model_version(
    db_session: Session, project: Project, admin_user: User, invalid_version: str
) -> None:
    model, version = _seed_model(db_session, project, admin_user)
    scoring = _input_table(db_session, project, f"scoring_{uuid.uuid4().hex[:6]}")
    staging = _Staging()
    run = _predict_run(
        db_session,
        model=model,
        version=version,
        table=scoring,
        actor=admin_user,
        staging=staging,
        scores=[0.1],
    )
    run.source_model_version_id = (
        None if invalid_version == "missing" else _seed_model(db_session, project, admin_user)[1].id
    )
    before = set(
        db_session.exec(select(DataTable.id).where(DataTable.project_id == project.id)).all()
    )
    rejected = False
    try:
        _finalize(db_session, run, staging)
    except ModelResultError as exc:
        assert "model version" in str(exc)
        rejected = True
    assert rejected, "Invalid admitted versions must not publish a prediction table"
    assert run.output_datatable_id is None
    assert (
        set(db_session.exec(select(DataTable.id).where(DataTable.project_id == project.id)).all())
        == before
    )


def _reconcile_completed_job(
    session: Session,
    project: Project,
    actor: User,
    monkeypatch: pytest.MonkeyPatch,
    finalize: Callable[..., None],
) -> ModelRun:
    """Reconcile a batch_predict run whose Azure job completed, with ``finalize`` stubbed."""

    model, version = _seed_model(session, project, actor)
    run = _predict_run(
        session,
        model=model,
        version=version,
        table=_input_table(session, project, f"scoring_{uuid.uuid4().hex[:6]}"),
        actor=actor,
        staging=_Staging(),
        scores=[0.1],
    )
    run.provider_job_id = modeling._job_name(run.id)
    run.lifecycle_claim_token = "dispatch"
    session.add(run)
    session.commit()

    class Client:
        def get_job(self, _name: str) -> dict[str, object]:
            return {"properties": {"status": "Completed"}}

    _patch_session(monkeypatch, session)
    monkeypatch.setattr(modeling, "_client", Client)
    monkeypatch.setattr(modeling, "azure_ml_staging_backend", lambda _settings: object())
    monkeypatch.setattr(modeling, "finalize_succeeded_run", finalize)

    modeling.reconcile_model_run.fn(str(run.id), "dispatch")

    session.rollback()
    session.refresh(run)
    return run


def test_completed_job_with_unfinalizable_output_fails_instead_of_retrying(
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def collide(session: Session, **_kwargs: object) -> None:
        session.rollback()
        raise IntegrityError(
            "INSERT INTO data_tables ...",
            {},
            Exception(
                'duplicate key value violates unique constraint "data_tables_pg_table_name_key"'
            ),
        )

    run = _reconcile_completed_job(db_session, project, admin_user, monkeypatch, collide)

    assert run.status == ModelRunStatus.FAILED.value
    assert run.terminal_error_code == "model_finalization_failed"
    assert "data_tables_pg_table_name_key" in (run.terminal_error_message or "")
    assert run.lifecycle_next_at is None
    assert run.lifecycle_claim_token is None
    assert run.cost_reconciliation_status == "pending"
    assert run.completed_at is not None
    assert run.cost_next_attempt_at == run.completed_at + timedelta(
        seconds=modeling.settings.model_azure_cost_initial_delay_seconds
    )


def test_transient_finalization_failure_keeps_retrying(
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def storage_down(_session: Session, **_kwargs: object) -> None:
        raise ConnectionError("blob storage unreachable")

    run = _reconcile_completed_job(db_session, project, admin_user, monkeypatch, storage_down)

    assert run.status == ModelRunStatus.RUNNING.value
    assert run.phase == "provider_reconciliation_pending"
    assert run.progress["reconciliation_policy"] == "bounded_retry"
    assert run.progress["reconcile_failures"] == 1
    assert (run.lifecycle_claim_token or "").startswith("d")  # handed to a successor
    assert run.lifecycle_next_at is not None
