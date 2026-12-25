"""Contracts for self-hosted profiles, video events models, video inputs, and approval."""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import ValidationError

from backend.modules.modeling.contracts import (
    ModelAssetCreate,
    ModelComputeProfileCreate,
    ModelInputBinding,
    ModelRunCreate,
    ModelVersionApproval,
)
from backend.modules.modeling.runner_contracts import (
    ModelComputeRunnerCreate,
    RunnerClaimRequest,
    RunnerCompletion,
    RunnerHeartbeat,
    RunnerResultManifest,
)
from backend.modules.modeling.runtime_compatibility import compute_runtime_compatibility


def _profile(**overrides: Any) -> dict[str, Any]:
    values: dict[str, Any] = {
        "name": "gpu-box",
        "display_name": "GPU box",
        "provider": "self_hosted",
        "region": "self-hosted",
        "instance_type": "rtx-5090",
        "quota_name": "self-hosted",
        "cores_per_instance": 16,
        "gpu_count_per_instance": 1,
        "max_runtime_seconds": 14_400,
        "hourly_rate_microusd": 1_200_000,
        "environment_id": "runner-label:gpu-5090",
        "code_id": "model-version-artifact",
        "runner_kind": "approved_custom",
    }
    values.update(overrides)
    return values


def test_self_hosted_profile_names_a_runner_label_and_the_version_artifact() -> None:
    profile = ModelComputeProfileCreate(**_profile())

    assert profile.provider == "self_hosted"
    assert profile.environment_id == "runner-label:gpu-5090"


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"environment_id": "gpu-5090"}, "runner-label:<label>"),
        ({"environment_id": "runner-label:GPU"}, "runner-label:<label>"),
        ({"environment_id": "runner-label:"}, "runner-label:<label>"),
        ({"environment_id": "runner-label:-gpu"}, "runner-label:<label>"),
        ({"code_id": "azureml:code:1"}, "model-version-artifact"),
        ({"runner_kind": "builtin_tabular"}, "approved_custom"),
        ({"tier": "spot"}, "spot"),
        ({"region": "   "}, "blank"),
        ({"hourly_rate_microusd": 0}, "greater than 0"),
    ],
)
def test_self_hosted_profile_rejects_an_invalid_shape(
    overrides: dict[str, Any], message: str
) -> None:
    with pytest.raises(ValidationError, match=message):
        ModelComputeProfileCreate(**_profile(**overrides))


def test_azure_profile_validation_is_unchanged() -> None:
    azure = _profile(
        provider="azure_ml_serverless",
        environment_id="azureml:lodge-env:3",
        code_id="azureml:lodge-code:7",
        gpu_count_per_instance=0,
        runner_kind="builtin_tabular",
    )
    assert ModelComputeProfileCreate(**azure).provider == "azure_ml_serverless"
    default_provider = {key: value for key, value in azure.items() if key != "provider"}
    assert ModelComputeProfileCreate(**default_provider).provider == "azure_ml_serverless"
    with pytest.raises(ValidationError, match="immutable version"):
        ModelComputeProfileCreate(**{**azure, "environment_id": "runner-label:gpu-5090"})
    with pytest.raises(ValidationError, match="immutable version"):
        ModelComputeProfileCreate(**{**azure, "code_id": "azureml:lodge-code:latest"})
    with pytest.raises(ValidationError, match="GPU profiles require"):
        ModelComputeProfileCreate(**{**azure, "gpu_count_per_instance": 1})


def test_video_events_model_takes_no_training_table() -> None:
    model = ModelAssetCreate(name="Possessions", task_type="video_events")

    assert model.target_column is None
    with pytest.raises(ValidationError, match="takes no training table"):
        ModelAssetCreate(name="Possessions", task_type="video_events", target_column="label")
    with pytest.raises(ValidationError, match="takes no training table"):
        ModelAssetCreate(
            name="Possessions", task_type="video_events", training_spec={"algorithm": "x"}
        )


def test_tabular_model_still_requires_its_training_table() -> None:
    with pytest.raises(ValidationError, match="requires training_table_id"):
        ModelAssetCreate(name="Churn", task_type="classification", target_column="churned")
    tabular = ModelAssetCreate(
        name="Churn",
        task_type="classification",
        training_table_id=uuid.uuid4(),
        training_transaction_id=uuid.uuid4(),
        target_column=" churned ",
    )
    assert tabular.target_column == "churned"


def test_input_binding_kinds() -> None:
    video = ModelInputBinding(role="prediction", kind="video", video_id=uuid.uuid4())
    assert video.table_id is None
    table = ModelInputBinding(role="context", table_id=uuid.uuid4(), transaction_id=uuid.uuid4())
    assert table.kind == "datatable"
    with pytest.raises(ValidationError, match="names video_id only"):
        ModelInputBinding(
            role="prediction", kind="video", video_id=uuid.uuid4(), table_id=uuid.uuid4()
        )
    assert ModelInputBinding(role="evaluation", kind="video", video_id=uuid.uuid4()).kind == "video"
    with pytest.raises(ValidationError, match="context input is a table"):
        ModelInputBinding(role="context", kind="video", video_id=uuid.uuid4())
    with pytest.raises(ValidationError, match="table_id and transaction_id only"):
        ModelInputBinding(role="prediction", video_id=uuid.uuid4())


def _video_run(**overrides: Any) -> dict[str, Any]:
    values: dict[str, Any] = {
        "run_kind": "batch_predict",
        "max_runtime_seconds": 7200,
        "source_model_version_id": str(uuid.uuid4()),
        "inputs": [
            {"role": "prediction", "kind": "video", "video_id": str(uuid.uuid4())},
            {
                "role": "context",
                "table_id": str(uuid.uuid4()),
                "transaction_id": str(uuid.uuid4()),
            },
        ],
    }
    values.update(overrides)
    return values


def _table(role: str) -> dict[str, str]:
    return {"role": role, "table_id": str(uuid.uuid4()), "transaction_id": str(uuid.uuid4())}


def test_context_table_may_accompany_any_run_kind() -> None:
    assert len(ModelRunCreate(**_video_run()).inputs) == 2
    evaluation = ModelRunCreate(
        **_video_run(
            run_kind="evaluate",
            inputs=[
                {"role": "evaluation", "kind": "video", "video_id": str(uuid.uuid4())},
                _table("context"),
            ],
        )
    )
    assert {binding.role for binding in evaluation.inputs} == {"evaluation", "context"}
    duplicate = _video_run()
    duplicate["inputs"].append(dict(duplicate["inputs"][1]))
    with pytest.raises(ValidationError, match="bound only once"):
        ModelRunCreate(**duplicate)


def test_training_may_start_from_a_source_version() -> None:
    train = ModelRunCreate(**_video_run(run_kind="train", inputs=[_table("train")]))
    assert train.source_model_version_id is not None
    tabular = ModelRunCreate(run_kind="train", max_runtime_seconds=600, inputs=[_table("train")])
    assert tabular.source_model_version_id is None


def test_draft_runs_evaluate_or_train_over_a_source_version() -> None:
    draft = ModelRunCreate(
        **_video_run(run_kind="evaluate", source_draft_revision=3, inputs=[_table("evaluation")])
    )
    assert draft.source_draft_revision == 3
    with pytest.raises(ValidationError, match="Build the draft into a version"):
        ModelRunCreate(**_video_run(source_draft_revision=3))
    with pytest.raises(ValidationError, match="requires source_model_version_id"):
        ModelRunCreate(
            run_kind="train",
            max_runtime_seconds=600,
            source_draft_revision=1,
            inputs=[_table("train")],
        )


def test_approval_needs_an_evaluation_or_a_note() -> None:
    assert ModelVersionApproval(note="  Reviewed on 3 games  ").note == "Reviewed on 3 games"
    assert ModelVersionApproval(evaluation_run_id=uuid.uuid4()).note is None
    with pytest.raises(ValidationError, match="evaluation run or an approval note"):
        ModelVersionApproval()
    with pytest.raises(ValidationError, match="evaluation run or an approval note"):
        ModelVersionApproval(note="   ")


def test_runner_registration_labels() -> None:
    runner = ModelComputeRunnerCreate(name="gym-5090", labels=["gpu-5090", "cuda12"])
    assert runner.labels == ["gpu-5090", "cuda12"]
    for labels in ([], ["GPU"], ["gpu", "gpu"], ["x" * 65]):
        with pytest.raises(ValidationError):
            ModelComputeRunnerCreate(name="gym-5090", labels=labels)
    with pytest.raises(ValidationError):
        ModelComputeRunnerCreate(name="Gym 5090", labels=["gpu"])
    with pytest.raises(ValidationError):
        RunnerClaimRequest(labels=["../etc"], runner_version="1.0.0")


def test_runner_protocol_bodies() -> None:
    beat = RunnerHeartbeat(
        lease_token="t", phase="inference", progress={"message": "frame 10", "percent": 5}
    )
    assert beat.progress.percent == 5
    with pytest.raises(ValidationError):
        RunnerHeartbeat(lease_token="t", phase="Inference Phase")
    with pytest.raises(ValidationError):
        RunnerHeartbeat(lease_token="t", phase="x", progress={"percent": 101})
    with pytest.raises(ValidationError, match="must report its result manifest"):
        RunnerCompletion(lease_token="t", status="succeeded")
    with pytest.raises(ValidationError, match="Only a succeeded run"):
        RunnerCompletion(
            lease_token="t",
            status="failed",
            result_manifest={
                "schema_version": 1,
                "status": "succeeded",
                "run_id": str(uuid.uuid4()),
                "model_id": str(uuid.uuid4()),
                "run_kind": "batch_predict",
                "predictions": {
                    "filename": "predictions.parquet",
                    "sha256": "a" * 64,
                    "size_bytes": 1,
                    "row_count": 1,
                    "columns": ["x"],
                },
            },
        )
    assert RunnerCompletion(lease_token="t", status="cancelled").error_message is None


def test_self_hosted_profiles_and_video_models_only_pair_with_each_other() -> None:
    video = SimpleNamespace(task_type="video_events", training_spec={})
    tabular = SimpleNamespace(task_type="classification", training_spec={})
    runner = SimpleNamespace(provider="self_hosted", runner_kind="approved_custom")
    azure = SimpleNamespace(
        provider="azure_ml_serverless",
        runner_kind="builtin_tabular",
        code_id="c",
        environment_id="e",
    )

    assert compute_runtime_compatibility(video, runner).compatible
    assert compute_runtime_compatibility(tabular, azure).compatible
    refused = compute_runtime_compatibility(video, azure)
    assert (refused.compatible, refused.code) == (False, "self_hosted_runner_required")
    refused = compute_runtime_compatibility(tabular, runner)
    assert (refused.compatible, refused.code) == (False, "self_hosted_runner_unsupported")


def _result(run_kind: str, **fields: Any) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "status": "succeeded",
        "run_id": str(uuid.uuid4()),
        "model_id": str(uuid.uuid4()),
        "run_kind": run_kind,
        **fields,
    }


def _bundle(*sizes: int) -> dict[str, Any]:
    return {
        "filename": "model-bundle.zip",
        "sha256": "b" * 64,
        "size_bytes": sum(sizes),
        "parts": [
            {"filename": f"model-bundle.zip.part{i:04d}", "sha256": "c" * 64, "size_bytes": size}
            for i, size in enumerate(sizes)
        ],
    }


def test_evaluation_result_reports_metrics_only() -> None:
    result = RunnerResultManifest.model_validate(
        _result("evaluate", metrics={"recall": 0.5, "n": 3})
    )
    assert result.metrics == {"recall": 0.5, "n": 3}
    for fields in (
        {},
        {"metrics": {}},
        {"metrics": {"recall": float("inf")}},
        {"metrics": {"recall": True}},
        {"metrics": {"recall": "0.5"}},
        {"metrics": {"recall": 0.5}, "bundle": _bundle(1)},
    ):
        with pytest.raises(ValidationError):
            RunnerResultManifest.model_validate(_result("evaluate", **fields))


def test_training_result_reports_a_bundle_in_parts_and_optional_metrics() -> None:
    result = RunnerResultManifest.model_validate(
        _result("train", bundle=_bundle(10, 5), metrics={"loss": 0.1})
    )
    assert result.bundle is not None and result.bundle.size_bytes == 15
    assert RunnerResultManifest.model_validate(_result("train", bundle=_bundle(1))).metrics is None
    broken = _bundle(10, 5)
    broken["size_bytes"] = 16
    with pytest.raises(ValidationError, match="do not add up"):
        RunnerResultManifest.model_validate(_result("train", bundle=broken))
    with pytest.raises(ValidationError):
        RunnerResultManifest.model_validate(_result("train", metrics={"loss": 0.1}))


def test_prediction_result_still_requires_its_table() -> None:
    with pytest.raises(ValidationError):
        RunnerResultManifest.model_validate(_result("batch_predict", metrics={"a": 1}))
