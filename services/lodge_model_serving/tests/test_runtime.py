from __future__ import annotations

import hashlib
import importlib.metadata
import json
from pathlib import Path

import joblib
import pandas as pd
import pytest
from sklearn.ensemble import RandomForestClassifier
from sklearn.pipeline import Pipeline

from lodge_model_runner.__main__ import _estimator, _fit
from lodge_model_serving.runtime import ModelRuntime


def test_runtime_preserves_predictions_probabilities_and_cold_start(tmp_path: Path) -> None:
    frame = pd.DataFrame(
        {
            "age": [21, 35, 52, 64, 29, 48],
            "segment": ["a", "a", "b", "b", "a", "b"],
            "label": ["no", "no", "yes", "yes", "no", "yes"],
        }
    )
    pipeline = Pipeline([("model", RandomForestClassifier(n_estimators=10, random_state=4))])
    encoded = pd.get_dummies(frame[["age", "segment"]], columns=["segment"])
    pipeline.fit(encoded, frame["label"])
    artifact = tmp_path / "model.joblib"
    joblib.dump(pipeline, artifact)
    manifest = {
        "schema_version": 1,
        "model_version_id": "00000000-0000-4000-8000-000000000001",
        "task_type": "classification",
        "input_schema": {
            "columns": [
                {"name": "age", "type": "number"},
                {"name": "segment_a", "type": "boolean"},
                {"name": "segment_b", "type": "boolean"},
            ]
        },
        "artifact": {
            "url": "https://storage.invalid/models/model.joblib",
            "sha256": hashlib.sha256(artifact.read_bytes()).hexdigest(),
        },
        "environment": {"scikit-learn": importlib.metadata.version("scikit-learn")},
    }
    runtime = ModelRuntime(manifest, pipeline, loaded_ms=123.0)
    rows = encoded.to_dict(orient="records")

    first, first_telemetry = runtime.predict(rows)
    second, second_telemetry = runtime.predict(rows)

    assert [row["prediction"] for row in first] == list(pipeline.predict(encoded))
    assert all(abs(sum(row["probabilities"].values()) - 1.0) < 1e-9 for row in first)
    assert first == second
    assert first_telemetry["cold_start"] is True
    assert first_telemetry["model_load_ms"] == 123.0
    assert second_telemetry["cold_start"] is False
    assert second_telemetry["model_load_ms"] == 0.0


def test_load_rejects_manifest_hash_mismatch(tmp_path: Path, monkeypatch) -> None:
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"schema_version": 1}), encoding="utf-8")
    monkeypatch.setenv("LODGE_MODEL_MANIFEST_FILE", str(manifest))
    monkeypatch.setenv("LODGE_MODEL_MANIFEST_SHA256", "0" * 64)

    try:
        ModelRuntime.load()
    except RuntimeError as exc:
        assert "manifest hash verification failed" in str(exc)
    else:
        raise AssertionError("hash mismatch must fail closed")


@pytest.mark.parametrize(
    ("task_type", "algorithm"),
    [
        ("regression", "ridge"),
        ("classification", "logistic_regression"),
        ("regression", "gradient_boosting"),
        ("classification", "gradient_boosting"),
        ("regression", "neural_network"),
        ("classification", "neural_network"),
    ],
)
def test_load_serves_runner_models(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    task_type: str,
    algorithm: str,
) -> None:
    # Five copies of eight rows leave room for the neural network's default
    # early-stopping validation split.
    frame = pd.DataFrame(
        {
            "age": [21.0, 25.0, 29.0, 35.0, 48.0, 52.0, 60.0, 64.0] * 5,
            "segment": ["a", "b", "a", "b", "a", "b", "a", "b"] * 5,
        }
    )
    target = pd.Series(
        (["no"] * 4 + ["yes"] * 4) * 5
        if task_type == "classification"
        else [1.5, 3.0, 4.5, 6.0, 7.5, 9.0, 10.5, 12.0] * 5
    )
    pipeline, _ = _estimator(
        {"task_type": task_type, "training_spec": {"algorithm": algorithm}},
        frame,
        ["age", "segment"],
    )
    _fit(pipeline, frame, target)
    artifact = tmp_path / "model.joblib"
    joblib.dump(pipeline, artifact, compress=3)
    manifest = tmp_path / "manifest.json"
    manifest.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "task_type": task_type,
                "input_schema": {"columns": [{"name": "age"}, {"name": "segment"}]},
                "artifact": {
                    "url": "https://storage.invalid/models/model.joblib",
                    "sha256": hashlib.sha256(artifact.read_bytes()).hexdigest(),
                },
                "environment": {"scikit-learn": importlib.metadata.version("scikit-learn")},
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("LODGE_MODEL_MANIFEST_FILE", str(manifest))
    monkeypatch.setenv(
        "LODGE_MODEL_MANIFEST_SHA256", hashlib.sha256(manifest.read_bytes()).hexdigest()
    )
    monkeypatch.setenv("LODGE_MODEL_ARTIFACT_FILE", str(artifact))

    runtime = ModelRuntime.load()
    results, _telemetry = runtime.predict(frame.to_dict(orient="records"))

    assert [row["prediction"] for row in results] == list(pipeline.predict(frame))
    if task_type == "classification":
        assert all(set(row["probabilities"]) == {"no", "yes"} for row in results)
        assert all(abs(sum(row["probabilities"].values()) - 1.0) < 1e-9 for row in results)
    else:
        assert all("probabilities" not in row for row in results)
