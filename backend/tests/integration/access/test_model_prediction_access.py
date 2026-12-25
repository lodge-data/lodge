"""Actual prediction finalization retains floors before native or Iceberg publication."""

import hashlib
import io
import json
import uuid

import pandas as pd
import pytest
from sqlalchemy import text
from sqlmodel import Session, select

from backend.config import settings
from backend.core.tables.duckdb import read_datatable_arrow
from backend.models.base import utcnow
from backend.models.modeling.lifecycle import ModelRun, ModelVersion
from backend.models.tables.data_tables import DataTable
from backend.models.tables.transactions import DataTableTransaction
from backend.modules.assets import AssetKind
from backend.modules.modeling.finalization import ModelResultError, finalize_succeeded_run
from backend.modules.modeling.snapshot_access import register_run
from backend.modules.modeling.snapshot_inputs import prepare_run_inputs
from backend.modules.object_storage import get_object_storage, project_storage_scope
from backend.modules.permissions.data_access.operation_gate import (
    OperationRefused,
    require_operation,
)
from backend.modules.permissions.data_access.operation_requirements import set_rule_operations
from backend.modules.permissions.data_access.record_admission import hidden_ids
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.integration.modeling.test_model_prediction_finalization import _Staging
from backend.tests.integration.access.test_model_snapshot_access import _worker
from backend.tests.integration.access.test_model_snapshot_access import access_fixture as access_fixture
from backend.tests.integration.access.test_model_snapshot_access import iceberg_catalog as iceberg_catalog
from backend.tests.integration.access.test_model_snapshot_access import native_storage as native_storage
from backend.tests.integration.access.test_model_snapshot_access import storage as storage
from backend.tests.integration.access.test_model_snapshot_access import world as world
from backend.tests.support.model_serving_access import serving_case

pytestmark = pytest.mark.integration


def _prediction(world, case, monkeypatch):
    run_id = uuid.uuid4()
    with world.as_viewer() as reader:
        version = reader.session.get(ModelVersion, case.version)
        training = reader.session.get(ModelRun, version.training_run_id)
        manifest = b'{"complete": true}'
        with project_storage_scope(world.f.tenant, world.f.project):
            get_object_storage().put(f"models/runs/{run_id}/input.json", manifest)
        run = ModelRun(
            id=run_id,
            project_id=world.f.project,
            tenant_id=world.f.tenant,
            model_id=case.model,
            run_kind="batch_predict",
            status="queued",
            phase="admitted",
            compute_profile_id=training.compute_profile_id,
            max_runtime_seconds=600,
            provider="azure_ml_serverless",
            input_bindings=[
                {
                    "kind": "datatable",
                    "role": "prediction",
                    "table_id": str(world.table_id),
                    "transaction_id": str(reader.table.live_transaction_id),
                }
            ],
            run_spec={},
            input_manifest_key=f"models/runs/{run_id}/input.json",
            input_manifest_sha256=hashlib.sha256(manifest).hexdigest(),
            output_prefix=f"models/runs/{run_id}/outputs",
            reserved_cost_microusd=1,
            requested_by=uuid.UUID(case.user.user_id),
            admitted_at=utcnow(),
            source_model_version_id=case.version,
        )
        reader.session.add(run)
        reader.session.flush()
        register_run(reader.session, run)
        reader.session.commit()
    with Session(world.owner_engine) as owner, _worker(monkeypatch, world):
        run = owner.get(ModelRun, run_id)
        run.status, run.phase = "provisioning", "staging_inputs"
        owner.add(run)
        owner.commit()
        prepare_run_inputs(owner, run)
        owner.commit()
        run.status, run.phase = "running", "provider_running"
        owner.add(run)
        owner.commit()
    return run_id


def _staging(run, scores):
    buffer = io.BytesIO()
    pd.DataFrame({"id": list(range(len(scores))), "prediction": scores}).to_parquet(buffer)
    payload = buffer.getvalue()
    staging = _Staging()
    prefix = f"runs/{run.id}/outputs"
    staging.objects[f"{prefix}/predictions.parquet"] = payload
    staging.objects[f"{prefix}/result-manifest.json"] = json.dumps(
        {
            "schema_version": 1,
            "status": "succeeded",
            "run_id": str(run.id),
            "model_id": str(run.model_id),
            "run_kind": run.run_kind,
            "predictions": {
                "filename": "predictions.parquet",
                "sha256": hashlib.sha256(payload).hexdigest(),
                "size_bytes": len(payload),
                "row_count": len(scores),
                "columns": ["id", "prediction"],
            },
        }
    ).encode()
    return staging


def test_repeat_actual_predictions_publish_one_protected_table(world, monkeypatch):
    monkeypatch.setattr(settings, "new_table_storage_format", world.storage_format)
    with serving_case(world, monkeypatch) as case:
        output_ids, transactions = [], []
        for scores in ([0.1, 0.2, 0.3], [0.8, 0.9]):
            run_id = _prediction(world, case, monkeypatch)
            with Session(world.owner_engine) as owner, _worker(monkeypatch, world):
                run = owner.get(ModelRun, run_id)
                finalize_succeeded_run(owner, run=run, staging=_staging(run, scores))
                owner.commit()
                output_ids.append(run.output_datatable_id)
                transactions.append(uuid.UUID(run.provider_state["prediction_transaction_id"]))
        assert output_ids[0] == output_ids[1]
        assert transactions[0] != transactions[1]
        with world.as_viewer() as reader:
            output = reader.session.get(DataTable, output_ids[0])
            assert output.storage_format == world.storage_format
            assert output.row_count == 2 and output.live_transaction_id == transactions[-1]
            assert not hidden_ids(reader.session, world.f.project, AssetKind.DATATABLE, output_ids)
        world.grant()
        with world.as_viewer() as reader:
            assert hidden_ids(reader.session, world.f.project, AssetKind.DATATABLE, output_ids)


def test_revoked_model_input_cannot_publish_or_advance_a_prediction_head(world, monkeypatch):
    monkeypatch.setattr(settings, "new_table_storage_format", world.storage_format)
    with serving_case(world, monkeypatch) as case:
        run_id = _prediction(world, case, monkeypatch)
        world.grant()
        with Session(world.owner_engine) as owner, _worker(monkeypatch, world):
            before = set(
                owner.exec(select(DataTable.id).where(DataTable.project_id == world.f.project))
            )
            run = owner.get(ModelRun, run_id)
            with pytest.raises(ModelResultError):
                finalize_succeeded_run(owner, run=run, staging=_staging(run, [0.7]))
            owner.rollback()
            assert (
                set(owner.exec(select(DataTable.id).where(DataTable.project_id == world.f.project)))
                == before
            )
            assert owner.get(ModelRun, run_id).output_datatable_id is None
            assert not owner.exec(
                select(DataTableTransaction).where(
                    DataTableTransaction.message.contains(str(run_id))
                )
            ).all()
            assert not owner.scalar(
                text(
                    "SELECT EXISTS(SELECT 1 FROM asset_edges "
                    "WHERE edge_metadata->>'model_run_id'=:id)"
                ),
                {"id": str(run_id)},
            )


def test_export_only_input_floor_allows_prediction_and_retains_download_restriction(
    world, monkeypatch
):
    key, rule = uuid.uuid4(), uuid.uuid4()
    with Session(world.owner_engine) as owner:
        owner.execute(
            text(
                "INSERT INTO access_keys(id,tenant_id,project_id,dimension_id,value,name) "
                "VALUES(:id,:t,:p,:d,'prediction-export','Prediction export')"
            ),
            {"id": key, "t": world.f.tenant, "p": world.f.project, "d": world.f.dimension},
        )
        floor = AccessRequirements(
            frozenset({ScopeRequirement(world.f.dimension, frozenset({key}))})
        )
        set_rule_operations(
            owner,
            world.f.project,
            AssetKind.DATATABLE,
            world.table_id,
            rule,
            frozenset({"export"}),
            AccessRequirements(),
            {"score": floor},
        )
        owner.commit()
    monkeypatch.setattr(settings, "new_table_storage_format", world.storage_format)
    with serving_case(world, monkeypatch) as case:
        run_id = _prediction(world, case, monkeypatch)
        with Session(world.owner_engine) as owner, _worker(monkeypatch, world):
            run = owner.get(ModelRun, run_id)
            finalize_succeeded_run(owner, run=run, staging=_staging(run, [0.7]))
            owner.commit()
            output_id = run.output_datatable_id
            set_rule_operations(
                owner,
                world.f.project,
                AssetKind.DATATABLE,
                world.table_id,
                rule,
                frozenset(),
                AccessRequirements(),
                {},
            )
            owner.commit()
        with world.as_viewer() as reader:
            output = reader.session.get(DataTable, output_id)
            assert read_datatable_arrow(reader.session, output).column(
                "prediction"
            ).to_pylist() == [0.7]
            with pytest.raises(OperationRefused):
                require_operation(
                    reader.session, world.f.project, AssetKind.DATATABLE, output_id, "export"
                )
