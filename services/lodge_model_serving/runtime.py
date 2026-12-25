"""Load one content-addressed model and execute its declared prediction contract."""

from __future__ import annotations

import importlib.metadata
import os
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import joblib
import pandas as pd
from sklearn.pipeline import Pipeline

from lodge_model_serving.manifest import (
    ServingConfigurationError,
    manifest_from_environment,
    read_blob,
    sha256_bytes,
)


def _verified_artifact(manifest: dict[str, Any], directory: Path) -> Path:
    artifact = manifest.get("artifact")
    if not isinstance(artifact, dict):
        raise ServingConfigurationError("Serving manifest omits artifact metadata")
    url = str(artifact.get("url") or "")
    expected = str(artifact.get("sha256") or "").lower()
    if len(expected) != 64:
        raise ServingConfigurationError("Serving artifact hash is invalid")
    local_artifact = os.environ.get("LODGE_MODEL_ARTIFACT_FILE", "").strip()
    payload = (
        Path(local_artifact).read_bytes()
        if local_artifact
        else read_blob(
            url,
            managed_identity_client_id=os.environ.get("AZURE_CLIENT_ID") or None,
        )
    )
    if sha256_bytes(payload) != expected:
        raise ServingConfigurationError("Serving artifact hash verification failed")
    path = directory / "model.joblib"
    path.write_bytes(payload)
    return path


def _verify_environment(manifest: dict[str, Any]) -> None:
    expected = manifest.get("environment")
    if not isinstance(expected, dict) or not expected:
        raise ServingConfigurationError("Serving manifest omits the frozen environment")
    mismatches = []
    for package, version in expected.items():
        if not isinstance(package, str) or not isinstance(version, str):
            raise ServingConfigurationError("Serving environment entries must be strings")
        try:
            actual = importlib.metadata.version(package)
        except importlib.metadata.PackageNotFoundError:
            actual = "missing"
        if actual != version:
            mismatches.append(f"{package}={actual} (expected {version})")
    if mismatches:
        raise ServingConfigurationError(
            "Serving environment does not match the trained artifact: " + ", ".join(mismatches)
        )


class ModelRuntime:
    """One loaded and hash-verified scikit-learn pipeline."""

    def __init__(self, manifest: dict[str, Any], pipeline: Pipeline, *, loaded_ms: float) -> None:
        self.manifest = manifest
        self.pipeline = pipeline
        self.loaded_ms = loaded_ms
        self._first_request = True
        columns = manifest.get("input_schema", {}).get("columns", [])
        self.feature_columns = [
            str(column["name"])
            for column in columns
            if isinstance(column, dict) and isinstance(column.get("name"), str)
        ]
        if not self.feature_columns:
            raise ServingConfigurationError("Serving manifest contains no input columns")

    @classmethod
    def load(cls) -> "ModelRuntime":
        started = time.perf_counter()
        _payload, manifest = manifest_from_environment()
        _verify_environment(manifest)
        with TemporaryDirectory(prefix="lodge-model-") as directory:
            artifact_path = _verified_artifact(manifest, Path(directory))
            value = joblib.load(artifact_path)
        if not isinstance(value, Pipeline):
            raise ServingConfigurationError("Model artifact is not a scikit-learn Pipeline")
        return cls(manifest, value, loaded_ms=(time.perf_counter() - started) * 1000)

    def predict(self, rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        if not rows:
            raise ValueError("Inference requires at least one row")
        frame = pd.DataFrame(rows)
        missing = sorted(set(self.feature_columns) - set(frame.columns))
        if missing:
            raise ValueError(f"Inference rows omit declared columns: {missing}")
        started = time.perf_counter()
        predicted = self.pipeline.predict(frame[self.feature_columns])
        results = [
            {"prediction": value.item() if hasattr(value, "item") else value}
            for value in predicted
        ]
        if self.manifest.get("task_type") == "classification" and hasattr(
            self.pipeline, "predict_proba"
        ):
            probabilities = self.pipeline.predict_proba(frame[self.feature_columns])
            classes = self.pipeline.named_steps["model"].classes_
            for row_index, result in enumerate(results):
                result["probabilities"] = {
                    str(class_name): float(probabilities[row_index, class_index])
                    for class_index, class_name in enumerate(classes)
                }
        inference_ms = (time.perf_counter() - started) * 1000
        cold_start = self._first_request
        self._first_request = False
        return results, {
            "row_count": len(results),
            "inference_ms": inference_ms,
            "model_load_ms": self.loaded_ms if cold_start else 0.0,
            "cold_start": cold_start,
        }
