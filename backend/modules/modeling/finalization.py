"""Verify Azure ML outputs and promote them into durable Lodge storage."""

from __future__ import annotations

import hashlib
import io
import json
import logging
import uuid
from tempfile import SpooledTemporaryFile
from typing import Any

import pandas as pd
from sqlalchemy import text
from sqlalchemy.exc import DataError, IntegrityError
from sqlmodel import Session, col, select

from backend.core.security.sql_safety import build_data_table_name
from backend.models.modeling.lifecycle import ModelAsset, ModelRun, ModelVersion
from backend.models.tables.data_tables import DataTable
from backend.models.tables.transactions import DataTableTransaction
from backend.models.video import VideoAsset
from backend.modules.modeling.cards import create_version_card
from backend.modules.modeling.evaluation_contracts import EvaluationExamples
from backend.modules.modeling.evaluation_output import prepare_evaluation_output
from backend.modules.modeling.run_lineage import record_training_lineage
from backend.modules.modeling.runner_finalization import RunnerResultError, finalize_runner_training
from backend.modules.modeling.tracking import ingest_metric_history
from backend.modules.modeling.trained_documentation import trained_version_documentation
from backend.modules.object_storage import ObjectStorageBackend, get_object_storage

logger = logging.getLogger(__name__)


class ModelResultError(RuntimeError):
    """Provider output is absent, malformed, or fails its content hash."""


# Errors a retry of the same finalization reproduces: rejected provider output,
# a constraint or data violation, or a value the table writer refuses. Transient
# storage, network, and connection failures stay outside and keep retrying.
DETERMINISTIC_FINALIZATION_ERRORS: tuple[type[BaseException], ...] = (
    ModelResultError,
    RunnerResultError,
    IntegrityError,
    DataError,
    KeyError,
    ValueError,
)


class ModelFinalizationFailed(RuntimeError):
    """A completed provider job whose output Lodge can never finalize."""

    def __init__(self, cause: BaseException) -> None:
        detail = getattr(cause, "orig", None) or cause
        super().__init__(f"Could not finalize model run output ({type(cause).__name__}): {detail}")


def prediction_input_identity(binding: dict[str, Any]) -> tuple[str, uuid.UUID]:
    """The asset a prediction input names: a table snapshot's table, or a video."""

    if binding.get("kind") == "video":
        return "video", uuid.UUID(str(binding["video_id"]))
    return "datatable", uuid.UUID(str(binding["table_id"]))


def prediction_output_physical_name(
    run: ModelRun, input_id: uuid.UUID, input_kind: str = "datatable"
) -> str:
    """Keep repeat runs together while isolating different admitted model versions."""

    asset = str(input_id) if input_kind == "datatable" else f"{input_kind}:{input_id}"
    identity = (
        f"{run.model_id}:{run.source_model_version_id}:{asset}:{run.project_branch_id or 'main'}"
    )
    if run.run_kind == "evaluate":
        identity = f"evaluation:{identity}"
    return f"model_predictions_{hashlib.sha256(identity.encode()).hexdigest()[:16]}"


def _input_display_name(session: Session, kind: str, input_id: uuid.UUID) -> str | None:
    if kind == "video":
        video = session.get(VideoAsset, input_id)
        return video.name if video is not None else None
    table = session.get(DataTable, input_id)
    return table.display_name if table is not None else None


def _publish_predictions(
    session: Session,
    *,
    run: ModelRun,
    frame: pd.DataFrame,
    prediction_hash: str,
) -> tuple[uuid.UUID, uuid.UUID]:
    """Publish a run's predictions as a new snapshot of the stable output table.

    Each (model version, prediction input asset, branch) owns one output Data Table. The
    first run creates it; every later run replaces it in place with a new
    snapshot transaction, so a daily schedule yields one table with a history
    instead of one table per run.
    """

    from backend.core.tables.ingestion.core import create_table_from_dataframe

    version_id = run.source_model_version_id
    version = None if version_id is None else session.get(ModelVersion, version_id)
    if version is None or version.model_id != run.model_id:
        raise ModelResultError("Admitted model version is missing or belongs to another model")
    role = "evaluation" if run.run_kind == "evaluate" else "prediction"
    bindings = [binding for binding in run.input_bindings if binding.get("role") == role]
    if len(bindings) != 1:
        raise ModelResultError(f"Run must bind exactly one {role} input")
    input_kind, input_id = prediction_input_identity(bindings[0])
    physical_name = prediction_output_physical_name(run, input_id, input_kind)
    pg_table_name = build_data_table_name(run.project_id, physical_name)
    # Serialize finalizers of this one output table (held until the table write
    # commits) so two runs cannot both find it absent and race to create it.
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"model_predictions:{pg_table_name}"},
    )
    existing = session.exec(
        select(DataTable).where(
            DataTable.project_id == run.project_id,
            DataTable.pg_table_name == pg_table_name,
        )
    ).first()
    if existing is not None:
        if existing.archived_at is not None:
            raise ModelResultError(
                f"Prediction output Data Table {existing.id} is archived; "
                "restore it before publishing new predictions"
            )
        display_name = existing.display_name
    else:
        model = session.get(ModelAsset, run.model_id)
        if model is None:
            raise ModelResultError("Model asset disappeared before prediction finalization")
        input_name = _input_display_name(session, input_kind, input_id)
        purpose = "evaluation" if run.run_kind == "evaluate" else "predictions"
        display_name = f"{model.name} v{version.version} {purpose}"
        if input_name is not None:
            display_name = f"{display_name} ({input_name})"
    datatable = create_table_from_dataframe(
        session,
        run.project_id,
        display_name=display_name[:256],
        df=frame,
        source_filename=f"model-run-{run.id}.parquet",
        target_datatable_id=existing.id if existing is not None else None,
        physical_name_hint=physical_name,
        transaction_message=f"Predictions from model run {run.id} (model version {version_id})",
        materialization_context={
            "producer_kind": "model_run",
            "producer_id": str(run.id),
            "model_id": str(run.model_id),
            "model_version_id": str(version_id),
            f"input_{input_kind}_id": str(input_id),
            "prediction_artifact_sha256": prediction_hash,
            "project_id": str(run.project_id),
        },
    )
    # Read the commit itself rather than ``live_transaction_id``: on a branch the
    # write advances the branch head, not necessarily the table's live pointer.
    transaction_id = session.exec(
        select(DataTableTransaction.id)
        .where(DataTableTransaction.datatable_id == datatable.id)
        .order_by(col(DataTableTransaction.committed_at).desc())
        .limit(1)
    ).first()
    if transaction_id is None:
        raise ModelResultError("Prediction Data Table has no committed transaction")
    return datatable.id, transaction_id


def _read_json(storage: ObjectStorageBackend, key: str) -> tuple[bytes, dict[str, Any]]:
    payload = storage.get(key)
    try:
        value = json.loads(payload)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ModelResultError(f"Invalid JSON result at {key}") from exc
    if not isinstance(value, dict):
        raise ModelResultError(f"Expected JSON object at {key}")
    return payload, value


def _copy_verified(
    *,
    source: ObjectStorageBackend,
    source_key: str,
    destination: ObjectStorageBackend,
    destination_key: str,
    expected_sha256: str,
    content_type: str,
) -> int:
    digest = hashlib.sha256()
    with SpooledTemporaryFile(max_size=64 * 1024 * 1024, mode="w+b") as spool:
        source.download_to(source_key, spool)
        size = spool.tell()
        spool.seek(0)
        for chunk in iter(lambda: spool.read(1024 * 1024), b""):
            digest.update(chunk)
        if digest.hexdigest() != expected_sha256:
            raise ModelResultError(f"SHA-256 mismatch for provider output {source_key}")
        spool.seek(0)
        destination.put(destination_key, spool, content_type=content_type)
    return size


def finalize_succeeded_run(
    session: Session,
    *,
    run: ModelRun,
    staging: ObjectStorageBackend,
) -> None:
    """Copy complete evidence and create an immutable candidate version."""

    if run.result_manifest_key is not None:
        return
    staging_prefix = f"runs/{run.id}/outputs"
    result_source_key = f"{staging_prefix}/result-manifest.json"
    result_bytes, result = _read_json(staging, result_source_key)
    if (
        result.get("schema_version") != 1
        or result.get("status") != "succeeded"
        or result.get("run_id") != str(run.id)
        or result.get("model_id") != str(run.model_id)
        or result.get("run_kind") != run.run_kind
    ):
        raise ModelResultError("Provider result manifest does not match the admitted run")
    destination = get_object_storage()
    result_hash = hashlib.sha256(result_bytes).hexdigest()
    result_key = f"models/runs/{run.id}/result-{result_hash}.json"
    destination.put(result_key, result_bytes, content_type="application/json")
    run.result_manifest_sha256 = result_hash

    if run.run_kind == "evaluate" or (run.provider == "self_hosted" and run.run_kind == "train"):
        # The result manifest copied above is the evaluation's durable evidence.
        if isinstance(result.get("metrics"), dict):
            run.result_summary = {"metrics": result["metrics"]}
        if run.run_kind == "train":
            finalize_runner_training(
                session,
                run=run,
                result=result,
                staging=staging,
                record_lineage=lambda: record_training_lineage(session, run),
            )
    elif run.run_kind == "train":
        model = session.exec(
            select(ModelAsset).where(ModelAsset.id == run.model_id).with_for_update()
        ).one_or_none()
        if model is None:
            raise ModelResultError("Model asset disappeared before version finalization")
        artifact = result.get("artifact")
        environment = result.get("environment_lock")
        metrics = result.get("metrics")
        input_schema = result.get("input_schema")
        # Optional: runners before lodge-model-runner v4 do not report it.
        training = result.get("training", {})
        if (
            not isinstance(artifact, dict)
            or not isinstance(environment, dict)
            or not isinstance(metrics, dict)
            or not isinstance(input_schema, dict)
        ):
            raise ModelResultError(
                "Training result omits artifact, environment, metrics, or schema"
            )
        if not isinstance(training, dict):
            raise ModelResultError("Training result 'training' summary must be an object")
        artifact_hash = str(artifact.get("sha256") or "")
        environment_hash = str(environment.get("sha256") or "")
        if len(artifact_hash) != 64 or len(environment_hash) != 64:
            raise ModelResultError("Training result contains an invalid content hash")
        artifact_key = f"models/{model.id}/artifacts/{artifact_hash}.joblib"
        artifact_size = _copy_verified(
            source=staging,
            source_key=f"{staging_prefix}/{artifact['filename']}",
            destination=destination,
            destination_key=artifact_key,
            expected_sha256=artifact_hash,
            content_type="application/octet-stream",
        )
        declared_size = int(artifact.get("size_bytes", -1))
        if artifact_size != declared_size:
            raise ModelResultError("Training artifact size does not match its manifest")
        environment_key = f"models/{model.id}/environments/{environment_hash}.json"
        _copy_verified(
            source=staging,
            source_key=f"{staging_prefix}/{environment['filename']}",
            destination=destination,
            destination_key=environment_key,
            expected_sha256=environment_hash,
            content_type="application/json",
        )
        latest = session.exec(
            select(ModelVersion.version)
            .where(
                ModelVersion.model_id == model.id,
                ModelVersion.project_branch_id == model.project_branch_id,
            )
            .order_by(col(ModelVersion.version).desc())
            .limit(1)
        ).first()
        version = ModelVersion(
            tenant_id=run.tenant_id,
            project_id=run.project_id,
            project_branch_id=run.project_branch_id,
            model_id=run.model_id,
            version=(latest or 0) + 1,
            training_run_id=run.id,
            runtime_kind=str(run.run_spec.get("runner_kind") or "builtin_tabular"),
            artifact_key=artifact_key,
            artifact_sha256=artifact_hash,
            artifact_size_bytes=artifact_size,
            manifest_key=result_key,
            manifest_sha256=result_hash,
            environment_lock_key=environment_key,
            environment_lock_sha256=environment_hash,
            input_schema=input_schema,
            output_schema=model.output_schema,
            metrics_summary=metrics,
            training_summary=training,
            created_by=run.requested_by,
        )
        session.add(version)
        session.flush()
        from backend.modules.modeling.snapshot_access import capture_version

        capture_version(
            session, version, sources=[{"asset_kind": "model", "asset_id": str(model.id)}]
        )
        run.output_model_version_id = version.id
        create_version_card(
            session,
            model=model,
            version=version,
            actor_id=run.requested_by,
            documentation_markdown=trained_version_documentation(model, version, run),
        )
        record_training_lineage(session, run)
        history_error = ingest_metric_history(session, run, result.get("metric_history"))
        if history_error is not None:
            logger.error("Run %s metric history was not stored: %s", run.id, history_error)
            run.provider_state = {**run.provider_state, "metric_history_error": history_error}
    if run.run_kind == "batch_predict" or (
        run.run_kind == "evaluate" and result.get("predictions") is not None
    ):
        predictions = result.get("predictions")
        if not isinstance(predictions, dict):
            raise ModelResultError("Batch prediction result omits its output artifact")
        prediction_hash = str(predictions.get("sha256") or "")
        prediction_key = f"models/runs/{run.id}/predictions-{prediction_hash}.parquet"
        size = _copy_verified(
            source=staging,
            source_key=f"{staging_prefix}/{predictions['filename']}",
            destination=destination,
            destination_key=prediction_key,
            expected_sha256=prediction_hash,
            content_type="application/x-parquet",
        )
        if size != int(predictions.get("size_bytes", -1)):
            raise ModelResultError("Prediction artifact size does not match its manifest")
        frame = pd.read_parquet(io.BytesIO(destination.get(prediction_key)))
        evaluation = None
        if run.run_kind == "evaluate":
            evaluation = EvaluationExamples.model_validate(result.get("evaluation"))
            frame, evaluation, structured_columns = prepare_evaluation_output(frame, evaluation)
            if len(frame) != predictions.get("row_count"):
                raise ModelResultError("Evaluation example count does not match its manifest")
        datatable_id, transaction_id = _publish_predictions(
            session,
            run=run,
            frame=frame,
            prediction_hash=prediction_hash,
        )
        run.output_datatable_id = datatable_id
        if evaluation is not None:
            run.result_summary = {
                **(run.result_summary or {}),
                "evaluation": {
                    **evaluation.model_dump(exclude_none=True),
                    "table_id": str(datatable_id),
                    "transaction_id": str(transaction_id),
                    "row_count": len(frame),
                    "structured_columns": structured_columns,
                },
            }
        run.provider_state = {
            **run.provider_state,
            "prediction_artifact_key": prediction_key,
            "prediction_artifact_sha256": prediction_hash,
            "prediction_row_count": predictions.get("row_count"),
            "prediction_columns": predictions.get("columns"),
            "prediction_transaction_id": str(transaction_id),
        }
    # Set last: publishing predictions commits mid-finalization, and this key is
    # the "already finalized" marker, so a failure after that commit must leave
    # it unset for the retry to finish the run instead of skipping it.
    run.result_manifest_key = result_key
    session.add(run)
