"""Complete per-example artifacts for tabular prediction and evaluation."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import pandas as pd
from sklearn.pipeline import Pipeline


def write_predictions(result: pd.DataFrame, output: Path) -> dict[str, Any]:
    path = output / "predictions.parquet"
    result.to_parquet(path, index=False)
    with path.open("rb") as source:
        digest = hashlib.file_digest(source, "sha256").hexdigest()
    return {
        "predictions": {
            "filename": path.name,
            "sha256": digest,
            "size_bytes": path.stat().st_size,
            "row_count": len(result),
            "columns": [
                {"name": str(name), "dtype": str(result[name].dtype)} for name in result.columns
            ],
        }
    }


def prediction_frame(
    manifest: dict[str, Any], frame: pd.DataFrame, pipeline: Pipeline, features: list[str]
) -> pd.DataFrame:
    result = pd.DataFrame(index=frame.index)
    for name in (manifest.get("entity_key_column"), manifest.get("event_time_column")):
        if name:
            if name not in frame.columns:
                raise ValueError(f"Prediction input is missing declared identity column {name!r}")
            result[name] = frame[name]
    result["prediction"] = pipeline.predict(frame[features])
    if manifest["task_type"] == "classification" and hasattr(pipeline, "predict_proba"):
        probabilities = pipeline.predict_proba(frame[features])
        classes = pipeline.named_steps["model"].classes_
        for index, class_name in enumerate(classes):
            result[f"probability_{class_name}"] = probabilities[:, index]
    return result


def evaluation_output(
    manifest: dict[str, Any], frame: pd.DataFrame, predicted: Any, output: Path
) -> dict[str, Any]:
    result = frame.copy()
    prediction = "model_prediction"
    while prediction in result.columns:
        prediction = "_" + prediction
    result[prediction] = predicted
    return {
        **write_predictions(result, output),
        "evaluation": {
            "schema_version": 1,
            "comparisons": [
                {
                    "label": manifest["target_column"],
                    "prediction": prediction,
                    "actual": manifest["target_column"],
                    "kind": "value",
                }
            ],
            "case_id_column": manifest.get("entity_key_column"),
            "context_columns": [
                str(column) for column in frame.columns if column != manifest["target_column"]
            ],
        },
    }
