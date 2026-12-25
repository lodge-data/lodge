"""A pipeline trains a model on a runner, evaluates the candidate on held-out rows, and an
approved version is switched into the pipelines that predict with the model.

The runner is simulated through its HTTP protocol (``RunnerHarness``); everything else (the
pipeline run, admission, finalization, approval and the definition update) is the real code.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from typing import Any, NamedTuple

import pandas as pd
import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.tables.ingestion.core import create_table_from_dataframe
from backend.models.access.users import User
from backend.models.modeling.lifecycle import ModelRun, ModelVersion
from backend.models.pipelines.enums import ManagedPipelineRunStatus
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.files import DataTableFile
from backend.modules.managed_pipelines.runs.execution import advance_pipeline_run
from backend.tests.api.admin.duckdb_query_layer_test_helpers import ingest
from backend.tests.api.modeling.test_model_runner_evaluation import _tar, _training_result, _upload_parts
from backend.tests.support.model_runner_fixtures import (
    MANIFEST,
    RunnerHarness,
    bundle_bytes,
    register,
    upload_file,
    video_world,
)

pytestmark = pytest.mark.integration

TRAINABLE: dict[str, Any] = {
    **MANIFEST,
    "entrypoints": {"evaluate": ["python", "evaluate.py"], "train": ["python", "train.py"]},
    "inputs": {
        "prediction": "video",
        "context": "datatable",
        "train": "datatable",
        "evaluation": "datatable",
    },
    "outputs": {"predictions": {"format": "parquet"}, "metrics": {"format": "json"}},
}
TRAINED = _tar(
    {
        "lodge-model.json": json.dumps(TRAINABLE).encode(),
        "MODEL_CARD.md": b"# Possessions calibrated\n\nCrossings calibrated on reviews.\n",
        "possessions/__main__.py": b"print('calibrated')\n",
    }
)

TRAINING_ROWS = pd.DataFrame(
    {
        "possession_key": ["g:1", "g:2"],
        "crossing_video_s": [10.5, 22.0],
        "reviewed": [10.1, 21.8],
    }
)


@pytest.fixture
def harness(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> RunnerHarness:
    world = video_world(admin_client, db_session, project, admin_user)
    harness = RunnerHarness(admin_client, db_session, monkeypatch, world)
    monkeypatch.setattr(
        "backend.modules.managed_pipelines.model_training_runtime.dispatch_model_run",
        harness._dispatch,
    )
    return harness


def _trainable_version(harness: RunnerHarness, project: Project) -> dict:
    file_id = upload_file(
        harness.client,
        project,
        "trainable.tar.gz",
        bundle_bytes(manifest=TRAINABLE, extra=b"trainable"),
        "application/gzip",
    )
    version = register(harness.client, harness.world.model["id"], file_id).json()
    approved = harness.client.post(
        f"/api/models/{harness.world.model['id']}/versions/{version['id']}/approve",
        json={"note": "Same predictions as before, adds training"},
    )
    assert approved.status_code == 200, approved.text
    return approved.json()


def _tables(harness: RunnerHarness, project: Project) -> tuple[DataTable, DataTable]:
    held_out = pd.DataFrame(
        {"possession_key": ["g:3"], "crossing_video_s": [40.0], "reviewed": [39.7]}
    )
    return (
        ingest(harness.session, project, TRAINING_ROWS, f"reviewed_train_{uuid.uuid4().hex[:6]}"),
        ingest(harness.session, project, held_out, f"reviewed_held_out_{uuid.uuid4().hex[:6]}"),
    )


def _definition(harness: RunnerHarness, project: Project, nodes: list[dict], **extra: Any) -> dict:
    response = harness.client.post(
        "/api/admin/pipelines/definitions",
        json={
            "project_id": str(project.id),
            "name": f"Pipeline {uuid.uuid4().hex[:6]}",
            "workspace_kind": "workflow_automation",
            "nodes": nodes,
            "triggers": [
                {
                    "trigger_key": "manual",
                    "trigger_type": "manual",
                    "display_name": "Manual run",
                    "config": {},
                },
                *extra.get("triggers", []),
            ],
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _start(harness: RunnerHarness, project: Project, actor: User, definition_id: str) -> uuid.UUID:
    response = harness.client.post(
        f"/api/admin/pipelines/definitions/{definition_id}/runs",
        json={"run_key": f"manual:train:{uuid.uuid4()}"},
    )
    assert response.status_code == 202, response.text
    run_id = uuid.UUID(response.json()["id"])
    _advance(harness, project, actor, run_id)
    return run_id


def _advance(harness: RunnerHarness, project: Project, actor: User, run_id: uuid.UUID) -> dict:
    # The pipeline worker advances a run as the person who started it.
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(actor.id))),
    ):
        advance_pipeline_run(harness.session, project=project, run_id=run_id, actor_id=actor.id)
        harness.session.commit()
    detail = harness.client.get(f"/api/admin/pipelines/runs/{run_id}")
    assert detail.status_code == 200, detail.text
    return {node["node_key"]: node for node in detail.json()["nodes"]}["train"]


def _claimed(harness: RunnerHarness, run_id: uuid.UUID) -> dict:
    harness.step()
    claim = harness.claim()
    assert claim.status_code == 200, claim.text
    assert claim.json()["run_id"] == str(run_id)
    return claim.json()


def _model_run(harness: RunnerHarness, asset_id: str) -> ModelRun:
    harness.session.expire_all()
    run = harness.session.get(ModelRun, uuid.UUID(asset_id))
    assert run is not None
    return run


class _Trained(NamedTuple):
    definition_id: str
    training: DataTable
    candidate_id: str
    evaluation_run_id: uuid.UUID


def _train_a_candidate(harness: RunnerHarness, project: Project, admin_user: User) -> _Trained:
    """Run the pipeline once through training and evaluation, checking each phase."""

    source = _trainable_version(harness, project)
    training, held_out = _tables(harness, project)
    definition = _definition(
        harness,
        project,
        [
            {
                "node_key": "train",
                "node_type": "model_train",
                "display_name": "Train",
                "config": {
                    "model_id": harness.world.model["id"],
                    "compute_profile_id": str(harness.world.profile.id),
                    "training_datatable_id": str(training.id),
                    "evaluation_datatable_id": str(held_out.id),
                    "max_runtime_seconds": 3600,
                },
            }
        ],
    )

    pipeline_run = _start(harness, project, admin_user, definition["id"])
    node = _advance(harness, project, admin_user, pipeline_run)
    assert node["status"] == ManagedPipelineRunStatus.RUNNING.value, node
    training_asset = node["output_assets"][0]
    training_run = _model_run(harness, training_asset["asset_id"])
    assert training_run.run_kind == "train"
    assert training_run.source_model_version_id == uuid.UUID(source["id"])
    assert [row["role"] for row in training_run.input_bindings] == ["train"]

    claim = _claimed(harness, training_run.id)
    assert [item["role"] for item in claim["manifest"]["inputs"]] == ["train"]
    lease = claim["lease_token"]
    parts = _upload_parts(harness, training_run.id, lease, TRAINED, 4096)
    done = harness.complete(
        training_run.id,
        lease,
        result_manifest=_training_result(
            harness, training_run.id, TRAINED, parts, metrics={"crossing_mae_s": 0.21}
        ),
    )
    assert done.status_code == 200, done.text
    harness.settle()

    node = _advance(harness, project, admin_user, pipeline_run)
    assert node["status"] == ManagedPipelineRunStatus.RUNNING.value, node
    roles = [asset["role"] for asset in node["output_assets"]]
    assert roles == ["model_training_run", "model_candidate_version", "model_evaluation_run"]
    candidate_id = node["output_assets"][1]["asset_id"]
    candidate = harness.session.get(ModelVersion, uuid.UUID(candidate_id))
    assert candidate is not None and candidate.state == "candidate"
    assert candidate.artifact_sha256 == hashlib.sha256(TRAINED).hexdigest()
    evaluation_run = _model_run(harness, node["output_assets"][2]["asset_id"])
    assert evaluation_run.run_kind == "evaluate"
    assert evaluation_run.source_model_version_id == candidate.id
    assert evaluation_run.input_bindings[0]["transaction_id"] == str(held_out.live_transaction_id)

    # The recovery sweep claims runs admitted inside a pipeline tick.
    harness._dispatch(evaluation_run.id)
    claim = _claimed(harness, evaluation_run.id)
    finished = harness.complete(
        evaluation_run.id,
        claim["lease_token"],
        result_manifest={
            "schema_version": 1,
            "status": "succeeded",
            "run_id": str(evaluation_run.id),
            "model_id": harness.world.model["id"],
            "run_kind": "evaluate",
            "metrics": {"crossing_mae_s": 0.3, "crossing_mae_s_approved": 0.45},
        },
    )
    assert finished.status_code == 200, finished.text
    harness.settle()

    node = _advance(harness, project, admin_user, pipeline_run)
    assert node["status"] == ManagedPipelineRunStatus.SUCCEEDED.value, node
    assert node["counts"]["phase"] == "candidate_ready"
    assert node["counts"]["version"] == candidate.version
    return _Trained(definition["id"], training, candidate_id, evaluation_run.id)


def test_pipeline_trains_evaluates_and_reuses_an_unchanged_candidate(
    harness: RunnerHarness, project: Project, admin_user: User
) -> None:
    trained = _train_a_candidate(harness, project, admin_user)

    # Same rows again: the step reuses the candidate rather than training another.
    runs_before = len(harness.client.get(f"/api/models/{harness.world.model['id']}/runs").json())
    second = _definition_run_with_same_data(harness, project, admin_user, trained.definition_id)
    assert second["status"] == ManagedPipelineRunStatus.SUCCEEDED.value, second
    assert second["counts"]["phase"] == "reused_output"
    assert second["output_assets"][1]["asset_id"] == trained.candidate_id
    runs_after = len(harness.client.get(f"/api/models/{harness.world.model['id']}/runs").json())
    assert runs_after == runs_before

    # The held-out evaluation is independent evidence, so the human gate can approve on it,
    # and the approved candidate becomes the version the next run trains from.
    approved = harness.client.post(
        f"/api/models/{harness.world.model['id']}/versions/{trained.candidate_id}/approve",
        json={"evaluation_run_id": str(trained.evaluation_run_id)},
    )
    assert approved.status_code == 200, approved.text
    third = _definition_run_with_same_data(harness, project, admin_user, trained.definition_id)
    assert third["counts"]["phase"] == "training", third
    retrain = _model_run(harness, third["output_assets"][0]["asset_id"])
    assert retrain.source_model_version_id == uuid.UUID(trained.candidate_id)


def _replace_rows(
    harness: RunnerHarness, project: Project, table: DataTable, rows: pd.DataFrame
) -> None:
    read = table.live_transaction_id
    create_table_from_dataframe(
        harness.session,
        project.id,
        display_name=table.display_name,
        df=rows,
        target_datatable_id=table.id,
    )
    harness.session.refresh(table)
    assert table.live_transaction_id != read


def test_a_replaced_training_snapshot_with_the_same_rows_is_reused(
    harness: RunnerHarness, project: Project, admin_user: User
) -> None:
    trained = _train_a_candidate(harness, project, admin_user)
    _replace_rows(harness, project, trained.training, TRAINING_ROWS)

    again = _definition_run_with_same_data(harness, project, admin_user, trained.definition_id)
    assert again["status"] == ManagedPipelineRunStatus.SUCCEEDED.value, again
    assert again["counts"]["phase"] == "reused_output"
    assert again["output_assets"][1]["asset_id"] == trained.candidate_id


def test_a_replaced_snapshot_of_a_restricted_table_trains_again_instead_of_failing(
    harness: RunnerHarness, project: Project, admin_user: User
) -> None:
    """A table that ever held restricted rows leaves the last run's inputs unverifiable."""
    trained = _train_a_candidate(harness, project, admin_user)
    _replace_rows(harness, project, trained.training, TRAINING_ROWS)
    files = harness.session.exec(
        select(DataTableFile).where(DataTableFile.datatable_id == trained.training.id)
    ).all()
    assert files
    for file in files:
        file.metadata_json = {"access": {"tuples": None, "open_rows": True}}
        harness.session.add(file)
    harness.session.commit()

    again = _definition_run_with_same_data(harness, project, admin_user, trained.definition_id)
    assert again["status"] == ManagedPipelineRunStatus.RUNNING.value, again
    assert again["counts"]["phase"] == "training"
    retrain = _model_run(harness, again["output_assets"][0]["asset_id"])
    assert retrain.input_bindings[0]["transaction_id"] == str(trained.training.live_transaction_id)


def test_a_candidate_can_be_approved_after_its_labels_change(
    harness: RunnerHarness, project: Project, admin_user: User
) -> None:
    trained = _train_a_candidate(harness, project, admin_user)
    binding = _model_run(harness, str(trained.evaluation_run_id)).input_bindings[0]
    held_out = harness.session.get(DataTable, uuid.UUID(binding["table_id"]))
    assert held_out is not None
    for table in (trained.training, held_out):
        _replace_rows(harness, project, table, TRAINING_ROWS.assign(reviewed=[11.0, 21.8]))

    approved = harness.client.post(
        f"/api/models/{harness.world.model['id']}/versions/{trained.candidate_id}/approve",
        json={"evaluation_run_id": str(trained.evaluation_run_id)},
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["state"] == "approved"


def _definition_run_with_same_data(
    harness: RunnerHarness, project: Project, actor: User, definition_id: str
) -> dict:
    run_id = _start(harness, project, actor, definition_id)
    detail = harness.client.get(f"/api/admin/pipelines/runs/{run_id}")
    return {node["node_key"]: node for node in detail.json()["nodes"]}["train"]


def _predict_node(version_id: str, video_id: str) -> dict:
    return {
        "node_key": "predict",
        "node_type": "model_predict",
        "display_name": "Predict",
        "config": {"model_version_id": version_id, "prediction_video_id": video_id},
    }


def test_an_approved_version_is_switched_into_the_pipelines_that_run_the_model(
    harness: RunnerHarness, project: Project
) -> None:
    world = harness.world
    model_id = world.model["id"]
    first = _definition(
        harness,
        project,
        [_predict_node(world.version["id"], str(world.video.id))],
        triggers=[
            {
                "trigger_key": "game_upload",
                "trigger_type": "webhook",
                "display_name": "Game upload",
                "config": {
                    "payload_schema": {
                        "type": "object",
                        "properties": {"video_id": {"type": "string"}},
                    },
                    "test_payload": {"video_id": "v"},
                },
            }
        ],
    )
    second = _definition(
        harness, project, [_predict_node(world.version["id"], str(world.video.id))]
    )
    unrelated = _definition(
        harness,
        project,
        [
            {
                "node_key": "query",
                "node_type": "ontology_query",
                "display_name": "Query",
                "config": {"entity_type": "possession"},
            }
        ],
    )
    trigger_ids = {trigger["trigger_key"]: trigger["id"] for trigger in first["triggers"]}

    steps = harness.client.get(f"/api/models/{model_id}/pipeline-steps")
    assert steps.status_code == 200, steps.text
    assert {row["definition_id"] for row in steps.json()} == {first["id"], second["id"]}
    assert {row["version"] for row in steps.json()} == {world.version["version"]}

    newer = _trainable_version(harness, project)
    candidate_file = upload_file(
        harness.client, project, "candidate.tar.gz", bundle_bytes(extra=b"c"), "application/gzip"
    )
    candidate = register(harness.client, model_id, candidate_file).json()
    url = f"/api/models/{model_id}/versions/{{}}/pipelines"

    refused = harness.client.post(
        url.format(candidate["id"]), json={"definition_ids": [first["id"]]}
    )
    assert refused.status_code == 409
    assert refused.json()["detail"]["code"] == "model_version_not_approved"
    no_step = harness.client.post(
        url.format(newer["id"]), json={"definition_ids": [unrelated["id"]]}
    )
    assert no_step.status_code == 409
    assert no_step.json()["detail"]["code"] == "pipeline_has_no_model_step"

    switched = harness.client.post(
        url.format(newer["id"]), json={"definition_ids": [first["id"], second["id"]]}
    )
    assert switched.status_code == 200, switched.text
    assert {row["model_version_id"] for row in switched.json()} == {newer["id"]}

    after = harness.client.get(f"/api/admin/pipelines/definitions/{first['id']}").json()
    predict = {node["node_key"]: node for node in after["nodes"]}["predict"]
    assert predict["config"]["model_version_id"] == newer["id"]
    assert predict["config"]["prediction_video_id"] == str(world.video.id)
    assert after["active_version"] == first["active_version"] + 1
    assert {trigger["trigger_key"]: trigger["id"] for trigger in after["triggers"]} == trigger_ids

    # Switching again to the same version writes no new definition version.
    again = harness.client.post(url.format(newer["id"]), json={"definition_ids": [first["id"]]})
    assert again.status_code == 200, again.text
    unchanged = harness.client.get(f"/api/admin/pipelines/definitions/{first['id']}").json()
    assert unchanged["active_version"] == after["active_version"]
