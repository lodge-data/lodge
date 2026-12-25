"""End-to-end tests for the credential-free Azure ML runtime."""

from __future__ import annotations

import json
import sys
import uuid
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import pytest

from lodge_model_runner.__main__ import _feature_columns, main
from lodge_model_runner.metrics import compute_metrics as _metrics


def _write_manifest(
    path: Path,
    *,
    kind: str,
    task_type: str,
    role: str,
    source_version: str | None = None,
    training_spec: dict[str, object] | None = None,
) -> None:
    manifest = {
        "schema_version": 1,
        "run_id": str(uuid.uuid4()),
        "model_id": str(uuid.uuid4()),
        "run_kind": kind,
        "task_type": task_type,
        "target_column": "target",
        "entity_key_column": "entity_id",
        "event_time_column": "observed_at",
        "training_spec": training_spec
        or {
            "algorithm": "random_forest",
            "random_seed": 7,
            "n_estimators": 20,
            "holdout_fraction": 0.2,
        },
        "source_model_version_id": source_version,
        "inputs": [
            {
                "role": role,
                "transaction_id": str(uuid.uuid4()),
                "schema": [
                    {"name": "entity_id", "type": "integer"},
                    {"name": "observed_at", "type": "string"},
                    {"name": "amount", "type": "number"},
                    {"name": "category", "type": "string"},
                    {"name": "target", "type": "string"},
                ],
            }
        ],
    }
    path.write_text(json.dumps(manifest), encoding="utf-8")


def _run(monkeypatch: pytest.MonkeyPatch, *args: str) -> None:
    monkeypatch.setattr(sys, "argv", ["lodge_model_runner", *args])
    main()


@pytest.mark.parametrize(
    ("task_type", "training_spec", "algorithm"),
    [
        ("classification", None, "random_forest"),
        ("regression", None, "random_forest"),
        (
            "classification",
            {"algorithm": "logistic_regression", "C": 0.5, "random_seed": 7},
            "logistic_regression",
        ),
        ("regression", {"algorithm": "ridge", "alpha": 2.0, "random_seed": 7}, "ridge"),
        ("classification", {"algorithm": "gradient_boosting"}, "gradient_boosting"),
        ("regression", {"algorithm": "gradient_boosting", "max_iter": 50}, "gradient_boosting"),
        ("classification", {"algorithm": "neural_network"}, "neural_network"),
        (
            "regression",
            {"algorithm": "neural_network", "hidden_layer_sizes": [16, 8]},
            "neural_network",
        ),
        ("classification", {"algorithm": "auto"}, "gradient_boosting"),
        ("regression", {"algorithm": "linear"}, "ridge"),
    ],
)
def test_train_evaluate_and_batch_predict_without_credentials(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    task_type: str,
    training_spec: dict[str, object] | None,
    algorithm: str,
) -> None:
    row_count = 120
    frame = pd.DataFrame(
        {
            "entity_id": range(row_count),
            "observed_at": [f"2026-09-{1 + index % 28:02d}" for index in range(row_count)],
            "amount": [float(index % 17) for index in range(row_count)],
            "category": ["north" if index % 2 else "south" for index in range(row_count)],
        }
    )
    frame["target"] = (
        ["high" if index % 3 else "low" for index in range(row_count)]
        if task_type == "classification"
        else [float(index % 17) * 2.5 for index in range(row_count)]
    )
    train_path = tmp_path / "train.parquet"
    frame.to_parquet(train_path, index=False)
    train_manifest = tmp_path / "train.json"
    _write_manifest(
        train_manifest,
        kind="train",
        task_type=task_type,
        role="train",
        training_spec=training_spec,
    )
    train_output = tmp_path / "train-output"

    _run(
        monkeypatch,
        "--manifest",
        str(train_manifest),
        "--output",
        str(train_output),
        "--train",
        str(train_path),
    )

    train_result = json.loads((train_output / "result-manifest.json").read_text())
    assert train_result["status"] == "succeeded"
    assert train_result["metrics"]["row_count"] == 24
    assert train_result["training"]["algorithm"] == algorithm
    assert train_result["training"]["requested_algorithm"] == (
        (training_spec or {}).get("algorithm", "random_forest")
    )
    assert (train_output / "model.joblib").stat().st_size == train_result["artifact"]["size_bytes"]
    fitted = joblib.load(train_output / "model.joblib")
    fitted_columns = {
        column
        for _, _, columns in fitted.named_steps["preprocess"].transformers_
        if isinstance(columns, list)
        for column in columns
    }
    assert fitted_columns == {"amount", "category"}
    if task_type == "classification":
        assert 0.0 <= train_result["metrics"]["roc_auc"] <= 1.0
        assert 0.0 <= train_result["metrics"]["brier"] <= 1.0

    version_id = str(uuid.uuid4())
    evaluation_manifest = tmp_path / "evaluation.json"
    _write_manifest(
        evaluation_manifest,
        kind="evaluate",
        task_type=task_type,
        role="evaluation",
        source_version=version_id,
    )
    evaluation_output = tmp_path / "evaluation-output"
    _run(
        monkeypatch,
        "--manifest",
        str(evaluation_manifest),
        "--output",
        str(evaluation_output),
        "--evaluation",
        str(train_path),
        "--model",
        str(train_output / "model.joblib"),
    )
    evaluation_result = json.loads((evaluation_output / "result-manifest.json").read_text())
    assert evaluation_result["evaluated_model_version_id"] == version_id
    assert evaluation_result["metrics"]["row_count"] == row_count
    examples = pd.read_parquet(evaluation_output / "predictions.parquet")
    mapping = evaluation_result["evaluation"]
    assert examples[mapping["comparisons"][0]["actual"]].tolist() == frame["target"].tolist()
    assert len(examples[mapping["comparisons"][0]["prediction"]]) == row_count
    assert examples["entity_id"].tolist() == frame["entity_id"].tolist()
    if task_type == "classification":
        assert {"accuracy", "f1_macro", "log_loss", "roc_auc", "brier"}.issubset(
            evaluation_result["metrics"]
        )
    else:
        assert "roc_auc" not in evaluation_result["metrics"]

    prediction_path = tmp_path / "prediction.parquet"
    frame.drop(columns=["target"]).to_parquet(prediction_path, index=False)
    prediction_manifest = tmp_path / "prediction.json"
    _write_manifest(
        prediction_manifest,
        kind="batch_predict",
        task_type=task_type,
        role="prediction",
        source_version=version_id,
    )
    prediction_output = tmp_path / "prediction-output"
    _run(
        monkeypatch,
        "--manifest",
        str(prediction_manifest),
        "--output",
        str(prediction_output),
        "--prediction",
        str(prediction_path),
        "--model",
        str(train_output / "model.joblib"),
    )
    prediction_result = json.loads((prediction_output / "result-manifest.json").read_text())
    predictions = pd.read_parquet(prediction_output / "predictions.parquet")
    assert prediction_result["predictions"]["row_count"] == row_count
    assert predictions["entity_id"].tolist() == frame["entity_id"].tolist()
    assert predictions["observed_at"].tolist() == frame["observed_at"].tolist()
    assert "prediction" in predictions
    if task_type == "classification":
        assert {"probability_high", "probability_low"}.issubset(predictions.columns)


def test_feature_columns_exclude_target_and_declared_identity_columns() -> None:
    frame = pd.DataFrame(
        {
            "forecast_key": ["WPS.WPSM|2026-09-26|2"],
            "issued_at": ["2026-09-24"],
            "amount": [1.0],
            "target": ["high"],
        }
    )
    schema = [{"name": name} for name in frame.columns]
    manifest = {
        "target_column": "target",
        "entity_key_column": "forecast_key",
        "event_time_column": "issued_at",
        "inputs": [{"schema": schema}],
    }
    assert _feature_columns(manifest, frame) == ["amount"]

    manifest["entity_key_column"] = None
    del manifest["event_time_column"]
    assert _feature_columns(manifest, frame) == ["forecast_key", "issued_at", "amount"]

    manifest.update(entity_key_column="forecast_key", event_time_column="issued_at")
    manifest["inputs"] = [{"schema": [{"name": "forecast_key"}, {"name": "target"}]}]
    with pytest.raises(ValueError, match="No feature columns remain"):
        _feature_columns(manifest, frame)


class _FixedProbabilities:
    """Stand-in pipeline returning fixed predictions and class probabilities."""

    def __init__(self, classes: list[str], probabilities: list[list[float]]) -> None:
        self.classes_ = np.array(classes)
        self._probabilities = np.array(probabilities)

    def predict(self, frame: pd.DataFrame) -> np.ndarray:
        return self.classes_[self._probabilities.argmax(axis=1)]

    def predict_proba(self, frame: pd.DataFrame) -> np.ndarray:
        return self._probabilities


def test_binary_metrics_score_the_second_class_as_positive() -> None:
    expected = pd.Series(["no", "yes", "no", "yes"])
    probabilities = [[0.9, 0.1], [0.2, 0.8], [0.6, 0.4], [0.3, 0.7]]
    metrics = _metrics(
        "classification",
        expected,
        _FixedProbabilities(["no", "yes"], probabilities),  # type: ignore[arg-type]
        pd.DataFrame(index=range(4)),
    )
    assert metrics["roc_auc"] == pytest.approx(1.0)
    assert metrics["brier"] == pytest.approx((0.01 + 0.04 + 0.16 + 0.09) / 4)
    assert {"accuracy", "f1_macro", "log_loss", "row_count"}.issubset(metrics)


def test_multiclass_metrics_report_ovr_macro_auc_without_brier() -> None:
    expected = pd.Series(["a", "b", "c", "a", "b", "c"])
    probabilities = [
        [0.8, 0.1, 0.1],
        [0.1, 0.8, 0.1],
        [0.1, 0.1, 0.8],
        [0.6, 0.2, 0.2],
        [0.2, 0.6, 0.2],
        [0.2, 0.2, 0.6],
    ]
    metrics = _metrics(
        "classification",
        expected,
        _FixedProbabilities(["a", "b", "c"], probabilities),  # type: ignore[arg-type]
        pd.DataFrame(index=range(6)),
    )
    assert metrics["roc_auc"] == pytest.approx(1.0)
    assert "brier" not in metrics


def test_single_class_evaluation_omits_auc_and_brier() -> None:
    expected = pd.Series(["yes", "yes", "yes"])
    metrics = _metrics(
        "classification",
        expected,
        _FixedProbabilities(  # type: ignore[arg-type]
            ["no", "yes"], [[0.2, 0.8], [0.4, 0.6], [0.1, 0.9]]
        ),
        pd.DataFrame(index=range(3)),
    )
    assert "roc_auc" not in metrics
    assert "brier" not in metrics
    assert metrics["accuracy"] == pytest.approx(1.0)
