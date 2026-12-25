"""Tabular quality metrics, with explicit probability coverage requirements."""

import math
from typing import Any

import pandas as pd
from sklearn.metrics import (
    accuracy_score,
    brier_score_loss,
    f1_score,
    log_loss,
    mean_absolute_error,
    mean_squared_error,
    r2_score,
    roc_auc_score,
)
from sklearn.pipeline import Pipeline


def compute_metrics(
    task_type: str,
    expected: pd.Series,
    pipeline: Pipeline,
    frame: pd.DataFrame,
    predicted: Any = None,
) -> dict[str, Any]:
    if predicted is None:
        predicted = pipeline.predict(frame)
    if task_type == "classification":
        metrics: dict[str, Any] = {
            "accuracy": float(accuracy_score(expected, predicted)),
            "f1_macro": float(f1_score(expected, predicted, average="macro")),
            "row_count": int(len(frame)),
        }
        if hasattr(pipeline, "predict_proba"):
            probabilities = pipeline.predict_proba(frame)
            classes = list(pipeline.classes_)
            metrics["log_loss"] = float(log_loss(expected, probabilities, labels=classes))
            metrics.update(probability_metrics(expected, probabilities, classes))
        return metrics
    return {
        "mae": float(mean_absolute_error(expected, predicted)),
        "rmse": float(math.sqrt(mean_squared_error(expected, predicted))),
        "r2": float(r2_score(expected, predicted)),
        "row_count": int(len(frame)),
    }


def probability_metrics(
    expected: pd.Series, probabilities: Any, classes: list[Any]
) -> dict[str, float]:
    """ROC AUC (and Brier for binary) when every class is present and known.

    AUC is undefined when the scored rows hold a single class, and neither
    metric is meaningful for labels the model never saw, so both are omitted
    rather than reported as a misleading number.
    """
    observed = set(expected.unique())
    if len(observed) < 2 or not observed.issubset(classes):
        return {}
    if len(classes) == 2:
        positive = expected.to_numpy() == classes[1]
        return {
            "roc_auc": float(roc_auc_score(positive, probabilities[:, 1])),
            "brier": float(brier_score_loss(positive, probabilities[:, 1])),
        }
    if observed != set(classes):
        return {}
    return {
        "roc_auc": float(
            roc_auc_score(
                expected, probabilities, multi_class="ovr", average="macro", labels=classes
            )
        )
    }
