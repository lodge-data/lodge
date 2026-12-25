"""Execute one immutable Lodge tabular train, evaluate, or prediction manifest."""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import math
import os
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import (
    HistGradientBoostingClassifier,
    HistGradientBoostingRegressor,
    RandomForestClassifier,
    RandomForestRegressor,
)
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression, Ridge
from sklearn.model_selection import train_test_split
from sklearn.neural_network import MLPClassifier, MLPRegressor
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, OrdinalEncoder, StandardScaler

from lodge_model_runner.metrics import compute_metrics
from lodge_model_runner.prediction_outputs import (
    evaluation_output,
    prediction_frame,
    write_predictions,
)

# Algorithms the runner fits, keyed to the task types each one supports.
_ALGORITHMS = {
    "random_forest": {"classification", "regression"},
    "ridge": {"regression"},
    "logistic_regression": {"classification"},
    "gradient_boosting": {"classification", "regression"},
    "neural_network": {"classification", "regression"},
}
# Strategy names the model UI offers, resolved to a concrete algorithm per task.
# The model keeps the requested name; the result manifest records both.
_ALIASES = {
    "auto": {"classification": "gradient_boosting", "regression": "gradient_boosting"},
    "linear": {"classification": "logistic_regression", "regression": "ridge"},
}
# Scale-sensitive estimators get standardized numeric features.
_SCALED = {"ridge", "logistic_regression", "neural_network"}
# Gradient boosting splits categorical codes natively, which caps a feature at
# 255 codes; the rarest categories beyond that share one infrequent code.
_MAX_BOOSTING_CATEGORIES = 255


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _atomic_json(path: Path, value: Any) -> None:
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(
        json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False),
        encoding="utf-8",
    )
    os.replace(temp, path)


def _read_manifest(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict) or value.get("schema_version") != 1:
        raise ValueError("Unsupported or invalid Lodge model run manifest")
    return value


def _feature_columns(manifest: dict[str, Any], frame: pd.DataFrame) -> list[str]:
    # The target and the declared identity columns are never features: an entity
    # key is unique per row and an event time is an ordering key, so encoding
    # either would memorise rows rather than learn from them.
    excluded = {
        name
        for name in (
            manifest["target_column"],
            manifest.get("entity_key_column"),
            manifest.get("event_time_column"),
        )
        if name
    }
    declared = [
        column["name"]
        for column in manifest.get("inputs", [])[0].get("schema", [])
        if isinstance(column, dict)
        and isinstance(column.get("name"), str)
        and column["name"] not in excluded
        and not column["name"].startswith("__")
    ]
    missing = sorted(set(declared) - set(frame.columns))
    if missing:
        raise ValueError(f"Input is missing declared feature columns: {missing}")
    if not declared:
        raise ValueError(
            "No feature columns remain after excluding the target and identity columns"
        )
    return declared


def _split_columns(frame: pd.DataFrame, feature_columns: list[str]) -> tuple[list[str], list[str]]:
    numeric = [name for name in feature_columns if pd.api.types.is_numeric_dtype(frame[name])]
    return numeric, [name for name in feature_columns if name not in numeric]


def _preprocessor(
    frame: pd.DataFrame,
    feature_columns: list[str],
    *,
    scale_numeric: bool = False,
    ordinal_categorical: bool = False,
) -> ColumnTransformer:
    numeric, categorical = _split_columns(frame, feature_columns)
    transformers: list[tuple[str, Any, list[str]]] = []
    if numeric:
        # Linear models and neural networks are scale-sensitive; tree ensembles are
        # not and keep the imputer-only branch so their fitted artifacts stay unchanged.
        numeric_steps: list[tuple[str, Any]] = [("imputer", SimpleImputer(strategy="median"))]
        if scale_numeric:
            numeric_steps.append(("scaler", StandardScaler()))
        transformers.append(("numeric", Pipeline(numeric_steps), numeric))
    if categorical:
        transformers.append(
            (
                "categorical",
                Pipeline(
                    [
                        ("imputer", SimpleImputer(strategy="most_frequent")),
                        (
                            "encoder",
                            # An unseen category becomes NaN, the missing-value
                            # branch of each gradient boosting split.
                            OrdinalEncoder(
                                handle_unknown="use_encoded_value",
                                unknown_value=math.nan,
                                max_categories=_MAX_BOOSTING_CATEGORIES,
                            )
                            if ordinal_categorical
                            else OneHotEncoder(handle_unknown="ignore", sparse_output=True),
                        ),
                    ]
                ),
                categorical,
            )
        )
    return ColumnTransformer(transformers, remainder="drop")


def _positive_number(
    spec: dict[str, Any], name: str, default: float, *, allow_zero: bool = False
) -> float:
    value = spec.get(name, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a number, got {value!r}")
    if not math.isfinite(value) or value < 0 or (value == 0 and not allow_zero):
        bound = "0 or greater" if allow_zero else "greater than 0"
        raise ValueError(f"{name} must be a finite number {bound}, got {value!r}")
    return float(value)


def _integer(spec: dict[str, Any], name: str, default: int, low: int, high: int) -> int:
    value = spec.get(name, default)
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise ValueError(f"{name} must be an integer between {low} and {high}, got {value!r}")
    return value


def _hidden_layer_sizes(spec: dict[str, Any]) -> tuple[int, ...]:
    value = spec.get("hidden_layer_sizes", [100])
    if (
        not isinstance(value, list)
        or not 1 <= len(value) <= 5
        or any(isinstance(size, bool) or not isinstance(size, int) for size in value)
        or not all(1 <= size <= 1024 for size in value)
    ):
        raise ValueError(
            "hidden_layer_sizes must be a list of 1 to 5 integers between 1 and 1024, "
            f"got {value!r}"
        )
    return tuple(value)


def _early_stopping(spec: dict[str, Any], default: bool | str) -> bool | str:
    value = spec.get("early_stopping", default)
    if isinstance(value, bool) or (default == "auto" and value == "auto"):
        return value
    choices = "true, false, or 'auto'" if default == "auto" else "true or false"
    raise ValueError(f"early_stopping must be {choices}, got {value!r}")


def _resolve_algorithm(manifest: dict[str, Any]) -> str:
    """The concrete algorithm a manifest trains, after resolving UI strategy names."""

    requested = (manifest.get("training_spec") or {}).get("algorithm", "random_forest")
    task_type = manifest["task_type"]
    if task_type not in ("classification", "regression"):
        raise ValueError(f"Unsupported task type: {task_type!r}")
    algorithm = (
        _ALIASES.get(requested, {}).get(task_type, requested)
        if isinstance(requested, str)
        else None
    )
    if algorithm not in _ALGORITHMS:
        raise ValueError(
            f"Unsupported algorithm {requested!r}; the tabular runner supports "
            + ", ".join(repr(name) for name in [*_ALIASES, *_ALGORITHMS])
        )
    if task_type not in _ALGORITHMS[algorithm]:
        raise ValueError(f"algorithm {algorithm!r} does not support {task_type} models")
    return algorithm


def _model(
    algorithm: str, task_type: str, spec: dict[str, Any], seed: int
) -> tuple[Any, dict[str, Any]]:
    """Build the estimator; also return the hyperparameters it was given."""

    classification = task_type == "classification"
    params: dict[str, Any]
    if algorithm == "ridge":
        params = {"alpha": _positive_number(spec, "alpha", 1.0)}
        return Ridge(**params), params
    if algorithm == "logistic_regression":
        params = {"C": _positive_number(spec, "C", 1.0), "max_iter": 2000}
        return LogisticRegression(**params, random_state=seed), params
    if algorithm == "gradient_boosting":
        params = {
            "learning_rate": _positive_number(spec, "learning_rate", 0.1),
            "max_iter": _integer(spec, "max_iter", 100, 1, 10000),
            "max_leaf_nodes": _integer(spec, "max_leaf_nodes", 31, 2, 4096),
            "l2_regularization": _positive_number(spec, "l2_regularization", 0.0, allow_zero=True),
            "early_stopping": _early_stopping(spec, "auto"),
        }
        if params["learning_rate"] > 1:
            raise ValueError(f"learning_rate must be at most 1, got {params['learning_rate']!r}")
        boosting = (
            HistGradientBoostingClassifier if classification else HistGradientBoostingRegressor
        )
        return boosting(**params, random_state=seed), params
    if algorithm == "neural_network":
        params = {
            "hidden_layer_sizes": _hidden_layer_sizes(spec),
            "alpha": _positive_number(spec, "alpha", 0.0001, allow_zero=True),
            "max_iter": _integer(spec, "max_iter", 500, 1, 10000),
            "early_stopping": _early_stopping(spec, True),
        }
        network = MLPClassifier if classification else MLPRegressor
        return network(**params, random_state=seed), params
    trees = int(spec.get("n_estimators", 200))
    if not 10 <= trees <= 5000:
        raise ValueError("n_estimators must be between 10 and 5000")
    common = {
        "n_estimators": trees,
        "random_state": seed,
        "n_jobs": -1,
        "max_depth": spec.get("max_depth"),
        "min_samples_leaf": int(spec.get("min_samples_leaf", 1)),
    }
    params = {name: common[name] for name in ("n_estimators", "max_depth", "min_samples_leaf")}
    if classification:
        params["class_weight"] = spec.get("class_weight")
        return RandomForestClassifier(**common, class_weight=spec.get("class_weight")), params
    return RandomForestRegressor(**common), params


def _estimator(
    manifest: dict[str, Any], frame: pd.DataFrame, features: list[str]
) -> tuple[Pipeline, dict[str, Any]]:
    """Return the unfitted pipeline and the training summary recorded for it."""

    spec = manifest.get("training_spec") or {}
    algorithm = _resolve_algorithm(manifest)
    seed = int(spec.get("random_seed", 42))
    model, params = _model(algorithm, manifest["task_type"], spec, seed)
    boosting = algorithm == "gradient_boosting"
    preprocess = _preprocessor(
        frame, features, scale_numeric=algorithm in _SCALED, ordinal_categorical=boosting
    )
    if boosting:
        # The preprocessor emits the numeric columns first, then the category codes.
        numeric, categorical = _split_columns(frame, features)
        model.set_params(categorical_features=[False] * len(numeric) + [True] * len(categorical))
    summary = {
        "requested_algorithm": spec.get("algorithm", "random_forest"),
        "algorithm": algorithm,
        "parameters": {**params, "random_seed": seed},
    }
    return Pipeline([("preprocess", preprocess), ("model", model)]), summary


def _fit(pipeline: Pipeline, features: pd.DataFrame, target: pd.Series) -> None:
    model = pipeline.named_steps["model"]
    if not (isinstance(model, MLPClassifier) and model.early_stopping):
        pipeline.fit(features, target)
        return
    # scikit-learn's MLP early stopping NaN-checks its predicted validation labels,
    # which raises for string classes (1.7.1 through 1.8.0). Fit on sorted integer
    # codes, then restore the labels: the fitted model is a stock MLPClassifier whose
    # predictions and probability columns are the original classes in sorted order.
    labels, codes = np.unique(target.to_numpy(), return_inverse=True)
    pipeline.fit(features, codes)
    model.classes_ = model._label_binarizer.classes_ = labels


#: Per-iteration series an estimator keeps while it fits, by fitted attribute.
_CURVES = {
    "loss_curve_": "training_loss",
    "train_score_": "training_score",
    "validation_scores_": "validation_score",
    "validation_score_": "validation_score",
}


def _metric_history(pipeline: Pipeline) -> tuple[list[dict[str, Any]], int]:
    """The estimator's per-iteration curves as step metrics, and how many points were skipped.

    Only estimators that iterate keep curves (the neural network and gradient boosting);
    others return nothing. A step whose value is not finite is skipped and counted.
    """

    model = pipeline.named_steps["model"]
    history: list[dict[str, Any]] = []
    skipped = 0
    for attribute, name in _CURVES.items():
        curve = getattr(model, attribute, None)
        if curve is None:
            continue
        for step, value in enumerate(np.asarray(curve, dtype=float).ravel()):
            if math.isfinite(value):
                history.append({"name": name, "step": step, "value": float(value)})
            else:
                skipped += 1
    return history, skipped


def _environment_lock() -> dict[str, str]:
    packages = ("joblib", "numpy", "pandas", "pyarrow", "scikit-learn")
    return {name: importlib.metadata.version(name) for name in packages}


def _train(manifest: dict[str, Any], train_path: Path, output: Path) -> dict[str, Any]:
    frame = pd.read_parquet(train_path)
    target = manifest["target_column"]
    if target not in frame.columns:
        raise ValueError(f"Training input is missing target column {target!r}")
    if frame.empty:
        raise ValueError("Training input contains no rows")
    features = _feature_columns(manifest, frame)
    spec = manifest.get("training_spec") or {}
    test_fraction = float(spec.get("holdout_fraction", 0.2))
    if not 0.05 <= test_fraction <= 0.5:
        raise ValueError("holdout_fraction must be between 0.05 and 0.5")
    stratify = frame[target] if manifest["task_type"] == "classification" else None
    train_frame, holdout_frame = train_test_split(
        frame,
        test_size=test_fraction,
        random_state=int(spec.get("random_seed", 42)),
        stratify=stratify,
    )
    pipeline, training = _estimator(manifest, train_frame, features)
    _fit(pipeline, train_frame[features], train_frame[target])
    metrics = compute_metrics(
        manifest["task_type"],
        holdout_frame[target],
        pipeline,
        holdout_frame[features],
    )
    artifact_path = output / "model.joblib"
    joblib.dump(pipeline, artifact_path, compress=3)
    lock_path = output / "environment-lock.json"
    _atomic_json(lock_path, _environment_lock())
    history, skipped = _metric_history(pipeline)
    if skipped:
        training = {**training, "skipped_non_finite_history_points": skipped}
    return {
        "artifact": {
            "filename": artifact_path.name,
            "sha256": _sha256(artifact_path),
            "size_bytes": artifact_path.stat().st_size,
        },
        "environment_lock": {
            "filename": lock_path.name,
            "sha256": _sha256(lock_path),
        },
        "metrics": metrics,
        "metric_history": history,
        "input_schema": {"columns": manifest["inputs"][0]["schema"]},
        "training": training,
    }


def _load_pipeline(path: Path) -> Pipeline:
    value = joblib.load(path)
    if not isinstance(value, Pipeline):
        raise ValueError("Model artifact is not a scikit-learn Pipeline")
    return value


def _evaluate(
    manifest: dict[str, Any],
    evaluation_path: Path,
    model_path: Path,
    output: Path,
) -> dict[str, Any]:
    frame = pd.read_parquet(evaluation_path)
    target = manifest["target_column"]
    if target not in frame.columns or frame.empty:
        raise ValueError("Evaluation input must contain target values and at least one row")
    features = _feature_columns(manifest, frame)
    pipeline = _load_pipeline(model_path)
    predicted = pipeline.predict(frame[features])
    return {
        **evaluation_output(manifest, frame, predicted, output),
        "metrics": compute_metrics(
            manifest["task_type"], frame[target], pipeline, frame[features], predicted
        ),
        "evaluated_model_version_id": manifest["source_model_version_id"],
        "evaluation_transaction_id": next(
            row["transaction_id"] for row in manifest["inputs"] if row["role"] == "evaluation"
        ),
    }


def _predict(
    manifest: dict[str, Any], prediction_path: Path, model_path: Path, output: Path
) -> dict[str, Any]:
    frame = pd.read_parquet(prediction_path)
    if frame.empty:
        raise ValueError("Prediction input contains no rows")
    result = prediction_frame(
        manifest, frame, _load_pipeline(model_path), _feature_columns(manifest, frame)
    )
    return {
        **write_predictions(result, output),
        "source_model_version_id": manifest["source_model_version_id"],
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--train", type=Path)
    parser.add_argument("--evaluation", type=Path)
    parser.add_argument("--prediction", type=Path)
    parser.add_argument("--model", type=Path)
    args = parser.parse_args()
    manifest = _read_manifest(args.manifest)
    args.output.mkdir(parents=True, exist_ok=True)
    kind = manifest["run_kind"]
    if kind == "train" and args.train:
        result = _train(manifest, args.train, args.output)
    elif kind == "evaluate" and args.evaluation and args.model:
        result = _evaluate(manifest, args.evaluation, args.model, args.output)
    elif kind == "batch_predict" and args.prediction and args.model:
        result = _predict(manifest, args.prediction, args.model, args.output)
    else:
        raise ValueError(f"Missing mounted inputs for {kind!r}")
    result_manifest = {
        "schema_version": 1,
        "run_id": manifest["run_id"],
        "model_id": manifest["model_id"],
        "run_kind": kind,
        "status": "succeeded",
        **result,
    }
    _atomic_json(args.output / "result-manifest.json", result_manifest)


if __name__ == "__main__":
    main()
