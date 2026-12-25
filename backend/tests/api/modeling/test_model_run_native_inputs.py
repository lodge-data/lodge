"""Model runs admit and stage native DataTable snapshots exactly as admitted.

A system administrator acting without a tenant header has no ambient storage
scope, so run admission must bind the model's own scope before it writes the
run manifest. Staging must export the full table as of the admitted
transaction: an append transaction's blob holds only its delta.
"""

from __future__ import annotations

import io
import uuid
from pathlib import Path

import pandas as pd
import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.config import settings
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import get_tenant_id
from backend.core.tables.ingestion.core import build_schema_snapshot
from backend.core.tables.transactions import commit_append
from backend.models.access.users import User
from backend.models.base import utcnow
from backend.models.modeling.lifecycle import ModelAsset, ModelComputePolicy, ModelRun
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.modeling import admission
from backend.modules.modeling.compute_admission import ComputeAdmission
from backend.modules.modeling.contracts import ModelInputBinding, ModelRunCreate
from backend.modules.modeling.staging import ModelInputStagingError, stage_run_inputs
from backend.modules.object_storage import project_storage_scope
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.object_storage.tenant_scoped import TenantScopedBackend
from backend.tests.api.admin.duckdb_query_layer_test_helpers import ingest
from backend.tests.integration.modeling.test_modeling_capacity import _profile

pytestmark = pytest.mark.integration


@pytest.fixture
def model_actor(admin_user: User):
    with principal_scope(AccessPrincipal("user", str(admin_user.id))):
        yield


def _tenant_scoped_storage(monkeypatch: pytest.MonkeyPatch, root: Path) -> LocalFilesystemBackend:
    monkeypatch.setattr(settings, "iceberg_enabled", False)
    monkeypatch.setattr(settings, "new_table_storage_format", "native")
    monkeypatch.setattr(settings, "object_storage_tenant_scoped", True)
    inner = LocalFilesystemBackend(root, signing_secret="test-signing-secret-32-chars")
    scoped = TenantScopedBackend(inner)
    monkeypatch.setattr("backend.modules.object_storage.factory.get_object_storage", lambda: scoped)
    monkeypatch.setattr(admission, "get_object_storage", lambda: scoped)
    return inner


def _append(session: Session, table: DataTable, frame: pd.DataFrame, key: str) -> None:
    commit_append(
        session,
        datatable_id=table.id,
        df=frame,
        schema_snapshot=build_schema_snapshot(frame),
        idempotency_key=key,
        enqueue_compaction=False,
    )
    session.commit()
    session.refresh(table)


def _model(session: Session, project: Project, actor: User) -> ModelAsset:
    model = ModelAsset(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"native-input-{uuid.uuid4()}",
        task_type="classification",
        target_column="spike",
        entity_key_column="forecast_key",
        input_schema={"columns": []},
        output_schema={"columns": []},
        training_spec={"algorithm": "random_forest"},
        release_policy={},
        created_by=actor.id,
        updated_by=actor.id,
    )
    session.add(model)
    session.commit()
    session.refresh(model)
    return model


def _admit_compute_without_catalog(
    monkeypatch: pytest.MonkeyPatch,
    session: Session,
    project: Project,
    actor: User,
) -> None:
    """Compute admission has its own suite; these tests exercise the inputs."""

    profile = _profile(tenant_id=project.tenant_id, actor_id=actor.id, name=str(uuid.uuid4()))
    policy = ModelComputePolicy(
        tenant_id=project.tenant_id,
        project_id=project.id,
        monthly_budget_microusd=10_000_000,
        per_run_limit_microusd=10_000_000,
        allowed_profile_ids=[str(profile.id)],
        allowed_regions=["eastus"],
        updated_by=actor.id,
    )
    session.add_all([profile, policy])
    session.commit()
    monkeypatch.setattr(
        admission,
        "admit_compute",
        lambda _session, **_kwargs: ComputeAdmission(profile, policy, 0, utcnow(), "override"),
    )


def _native_table(session: Session, project: Project) -> DataTable:
    return ingest(
        session,
        project,
        pd.DataFrame(
            {
                "forecast_key": ["k0", "k1"],
                "load_mw": [10.5, 11.0],
                "spike": ["no", "yes"],
            }
        ),
        f"model_train_rows_{uuid.uuid4().hex[:8]}",
    )


def test_system_admin_without_tenant_header_admits_a_native_table_run(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    inner = _tenant_scoped_storage(monkeypatch, tmp_path)
    _admit_compute_without_catalog(monkeypatch, db_session, project, admin_user)
    monkeypatch.setattr(
        "backend.api.modeling.routes.dispatch_model_run", lambda _id, **_kwargs: None
    )
    table = _native_table(db_session, project)
    model = _model(db_session, project, admin_user)
    assert admin_user.tenant_id is None

    response = admin_client.post(
        f"/api/models/{model.id}/runs",
        json={
            "run_kind": "train",
            "max_runtime_seconds": 1800,
            "inputs": [
                {
                    "role": "train",
                    "table_id": str(table.id),
                    "transaction_id": str(table.live_transaction_id),
                }
            ],
        },
    )

    assert response.status_code == 202, response.text
    run = db_session.get(ModelRun, uuid.UUID(response.json()["id"]))
    assert run is not None
    assert inner.exists(f"tenants/{project.tenant_id}/{run.input_manifest_key}")
    assert run.input_bindings[0]["row_count"] == 2


def test_unexpected_admission_failure_returns_a_structured_error(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    model = _model(db_session, project, admin_user)

    def explode(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("storage exploded")

    monkeypatch.setattr("backend.api.modeling.routes.admit_model_run", explode)

    response = admin_client.post(
        f"/api/models/{model.id}/runs",
        json={
            "run_kind": "train",
            "max_runtime_seconds": 1800,
            "inputs": [
                {
                    "role": "train",
                    "table_id": str(uuid.uuid4()),
                    "transaction_id": str(uuid.uuid4()),
                }
            ],
        },
    )

    assert response.status_code == 500
    assert response.json()["detail"]["code"] == "model_request_failed"


@pytest.mark.parametrize("role", ["train", "evaluation", "prediction"])
@pytest.mark.usefixtures("model_actor")
def test_staging_exports_the_full_table_as_of_the_admitted_transaction(
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    role: str,
) -> None:
    _tenant_scoped_storage(monkeypatch, tmp_path / "lodge")
    _admit_compute_without_catalog(monkeypatch, db_session, project, admin_user)
    table = _native_table(db_session, project)
    first_transaction_id = table.live_transaction_id
    _append(
        db_session,
        table,
        pd.DataFrame(
            {"forecast_key": ["k2", "k3"], "load_mw": [30.0, 9.0], "spike": ["yes", "no"]}
        ),
        "native-model-append-1",
    )
    admitted_transaction_id = table.live_transaction_id
    model = _model(db_session, project, admin_user)
    assert get_tenant_id() is None

    run = admission.admit_model_run(
        db_session,
        model=model,
        actor_id=admin_user.id,
        body=ModelRunCreate(
            run_kind="train",
            max_runtime_seconds=1800,
            inputs=[
                ModelInputBinding(
                    role="train", table_id=table.id, transaction_id=admitted_transaction_id
                )
            ],
        ),
    )
    db_session.commit()
    run_spec = dict(run.run_spec)
    run_spec["inputs"] = [{**run.run_spec["inputs"][0], "role": role}]
    assert run_spec["inputs"][0]["row_count"] == 4
    # Rows committed after admission are not part of the run.
    _append(
        db_session,
        table,
        pd.DataFrame({"forecast_key": ["k4"], "load_mw": [1.0], "spike": ["no"]}),
        "native-model-append-2",
    )
    destination = LocalFilesystemBackend(
        tmp_path / "staging", signing_secret="test-signing-secret-32-chars"
    )

    with project_storage_scope(project.tenant_id, project.id):
        _manifest_uri, input_uris, _output_uri = stage_run_inputs(
            db_session,
            run_id=str(run.id),
            run_spec=run_spec,
            destination=destination,
            datastore_name="lodge_models",
        )

    key = f"runs/{run.id}/inputs/{role}-{admitted_transaction_id}.parquet"
    assert input_uris[role].endswith(key)
    staged = pd.read_parquet(io.BytesIO(destination.get(key)))
    assert sorted(staged["forecast_key"]) == ["k0", "k1", "k2", "k3"]
    assert first_transaction_id != admitted_transaction_id


def test_staging_rejects_an_export_that_differs_from_the_admitted_row_count(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _tenant_scoped_storage(monkeypatch, tmp_path / "lodge")
    table = _native_table(db_session, project)
    binding = {
        "role": "train",
        "table_id": str(table.id),
        "transaction_id": str(table.live_transaction_id),
        "row_count": 3,
    }
    destination = LocalFilesystemBackend(
        tmp_path / "staging", signing_secret="test-signing-secret-32-chars"
    )

    with pytest.raises(ModelInputStagingError, match="exported 2 rows"):
        with project_storage_scope(project.tenant_id, project.id):
            stage_run_inputs(
                db_session,
                run_id=str(uuid.uuid4()),
                run_spec={"inputs": [binding]},
                destination=destination,
                datastore_name="lodge_models",
            )
