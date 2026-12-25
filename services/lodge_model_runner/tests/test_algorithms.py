"""Tabular estimator configuration and fitting behavior."""

from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest

from lodge_model_runner.__main__ import _estimator, _fit


def _linear_frame() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "amount": [1.0, 2.0, None, 4.0, 1000.0, 6.0],
            "category": ["a", "b", "a", None, "b", "a"],
        }
    )


def _linear_manifest(task_type: str, **spec: object) -> dict[str, object]:
    return {"task_type": task_type, "training_spec": spec}


@pytest.mark.parametrize(
    ("task_type", "spec", "model_type", "parameters"),
    [
        ("regression", {"algorithm": "ridge"}, "Ridge", {"alpha": 1.0}),
        ("regression", {"algorithm": "ridge", "alpha": 3}, "Ridge", {"alpha": 3.0}),
        (
            "classification",
            {"algorithm": "logistic_regression"},
            "LogisticRegression",
            {"C": 1.0, "max_iter": 2000},
        ),
        (
            "classification",
            {"algorithm": "logistic_regression", "C": 0.25},
            "LogisticRegression",
            {"C": 0.25, "max_iter": 2000},
        ),
    ],
)
def test_linear_models_standardize_numeric_features(
    task_type: str,
    spec: dict[str, object],
    model_type: str,
    parameters: dict[str, object],
) -> None:
    frame = _linear_frame()
    pipeline, _ = _estimator(_linear_manifest(task_type, **spec), frame, ["amount", "category"])
    model = pipeline.named_steps["model"]
    assert type(model).__name__ == model_type
    assert {name: model.get_params()[name] for name in parameters} == parameters
    transformers = {
        name: steps for name, steps, _ in pipeline.named_steps["preprocess"].transformers
    }
    assert [name for name, _ in transformers["numeric"].steps] == ["imputer", "scaler"]
    assert [name for name, _ in transformers["categorical"].steps] == ["imputer", "encoder"]


def test_random_forest_numeric_branch_is_not_scaled() -> None:
    pipeline, _ = _estimator(
        _linear_manifest("regression", algorithm="random_forest", n_estimators=10),
        _linear_frame(),
        ["amount", "category"],
    )
    numeric = {name: steps for name, steps, _ in pipeline.named_steps["preprocess"].transformers}[
        "numeric"
    ]
    assert [name for name, _ in numeric.steps] == ["imputer"]


def test_logistic_regression_predicts_probabilities() -> None:
    frame = pd.DataFrame(
        {
            "amount": [float(index) for index in range(40)],
            "category": ["a" if index % 2 else "b" for index in range(40)],
        }
    )
    target = ["high" if index >= 20 else "low" for index in range(40)]
    pipeline, _ = _estimator(
        _linear_manifest("classification", algorithm="logistic_regression"),
        frame,
        ["amount", "category"],
    )
    pipeline.fit(frame, target)
    probabilities = pipeline.predict_proba(frame)
    assert probabilities.shape == (40, 2)
    assert np.allclose(probabilities.sum(axis=1), 1.0)
    assert list(pipeline.classes_) == ["high", "low"]


@pytest.mark.parametrize(
    ("task_type", "spec", "message"),
    [
        ("regression", {"algorithm": "xgboost"}, "Unsupported algorithm 'xgboost'"),
        ("classification", {"algorithm": "ridge"}, "'ridge' does not support classification"),
        ("regression", {"algorithm": "logistic_regression"}, "does not support regression"),
        (
            "regression",
            {"algorithm": "ridge", "alpha": 0},
            "alpha must be a finite number greater than 0",
        ),
        ("regression", {"algorithm": "ridge", "alpha": -1.5}, "alpha must be a finite number"),
        ("regression", {"algorithm": "ridge", "alpha": float("inf")}, "alpha must be a finite"),
        ("regression", {"algorithm": "ridge", "alpha": "1.0"}, "alpha must be a number"),
        ("regression", {"algorithm": "ridge", "alpha": True}, "alpha must be a number"),
        ("classification", {"algorithm": "logistic_regression", "C": 0}, "C must be a finite"),
        ("classification", {"algorithm": "logistic_regression", "C": None}, "C must be a number"),
    ],
)
def test_linear_model_specs_are_validated(
    task_type: str, spec: dict[str, object], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        _estimator(_linear_manifest(task_type, **spec), _linear_frame(), ["amount", "category"])


@pytest.mark.parametrize(
    ("task_type", "requested", "resolved", "model_type"),
    [
        ("classification", "auto", "gradient_boosting", "HistGradientBoostingClassifier"),
        ("regression", "auto", "gradient_boosting", "HistGradientBoostingRegressor"),
        ("classification", "linear", "logistic_regression", "LogisticRegression"),
        ("regression", "linear", "ridge", "Ridge"),
        (
            "classification",
            "gradient_boosting",
            "gradient_boosting",
            "HistGradientBoostingClassifier",
        ),
        ("regression", "gradient_boosting", "gradient_boosting", "HistGradientBoostingRegressor"),
        ("classification", "neural_network", "neural_network", "MLPClassifier"),
        ("regression", "neural_network", "neural_network", "MLPRegressor"),
    ],
)
def test_ui_strategy_names_resolve_to_a_recorded_algorithm(
    task_type: str, requested: str, resolved: str, model_type: str
) -> None:
    pipeline, summary = _estimator(
        _linear_manifest(task_type, algorithm=requested), _linear_frame(), ["amount", "category"]
    )
    assert type(pipeline.named_steps["model"]).__name__ == model_type
    assert summary["requested_algorithm"] == requested
    assert summary["algorithm"] == resolved
    assert summary["parameters"]["random_seed"] == 42
    json.dumps(summary)


def test_gradient_boosting_defaults_and_native_categories() -> None:
    pipeline, summary = _estimator(
        _linear_manifest("classification", algorithm="gradient_boosting"),
        _linear_frame(),
        ["amount", "category"],
    )
    assert summary["parameters"] == {
        "learning_rate": 0.1,
        "max_iter": 100,
        "max_leaf_nodes": 31,
        "l2_regularization": 0.0,
        "early_stopping": "auto",
        "random_seed": 42,
    }
    assert pipeline.named_steps["model"].categorical_features == [False, True]
    transformers = {
        name: steps for name, steps, _ in pipeline.named_steps["preprocess"].transformers
    }
    assert [name for name, _ in transformers["numeric"].steps] == ["imputer"]
    assert type(transformers["categorical"].named_steps["encoder"]).__name__ == "OrdinalEncoder"


def test_gradient_boosting_handles_unseen_and_high_cardinality_categories() -> None:
    row_count = 600
    frame = pd.DataFrame(
        {
            "amount": [float(index % 23) for index in range(row_count)],
            # 300 distinct values exceed the 255 native category codes.
            "code": [f"c{index % 300}" for index in range(row_count)],
        }
    )
    target = ["yes" if index % 23 > 11 else "no" for index in range(row_count)]
    pipeline, _ = _estimator(
        _linear_manifest("classification", algorithm="gradient_boosting", max_iter=20),
        frame,
        ["amount", "code"],
    )
    pipeline.fit(frame, target)
    unseen = pd.DataFrame({"amount": [3.0, 20.0], "code": ["never-seen", None]})
    probabilities = pipeline.predict_proba(unseen)
    assert probabilities.shape == (2, 2)
    assert np.allclose(probabilities.sum(axis=1), 1.0)
    assert list(pipeline.predict(unseen)) == ["no", "yes"]


def test_neural_network_standardizes_and_records_its_parameters() -> None:
    pipeline, summary = _estimator(
        _linear_manifest(
            "regression",
            algorithm="neural_network",
            hidden_layer_sizes=[32, 16],
            alpha=0.01,
            max_iter=300,
            early_stopping=False,
            random_seed=3,
        ),
        _linear_frame(),
        ["amount", "category"],
    )
    model = pipeline.named_steps["model"]
    assert (model.hidden_layer_sizes, model.alpha, model.max_iter) == ((32, 16), 0.01, 300)
    assert (model.early_stopping, model.random_state) == (False, 3)
    assert summary["parameters"] == {
        "hidden_layer_sizes": (32, 16),
        "alpha": 0.01,
        "max_iter": 300,
        "early_stopping": False,
        "random_seed": 3,
    }
    transformers = {
        name: steps for name, steps, _ in pipeline.named_steps["preprocess"].transformers
    }
    assert [name for name, _ in transformers["numeric"].steps] == ["imputer", "scaler"]
    _, defaults = _estimator(
        _linear_manifest("classification", algorithm="neural_network"),
        _linear_frame(),
        ["amount", "category"],
    )
    assert defaults["parameters"]["early_stopping"] is True
    assert defaults["parameters"]["hidden_layer_sizes"] == (100,)


@pytest.mark.parametrize(
    ("task_type", "spec", "message"),
    [
        ("classification", {"algorithm": "linear", "C": -1}, "C must be a finite number"),
        ("regression", {"algorithm": "linear", "alpha": 0}, "alpha must be a finite number"),
        (
            "regression",
            {"algorithm": "gradient_boosting", "learning_rate": 0},
            "learning_rate must be a finite number greater than 0",
        ),
        (
            "regression",
            {"algorithm": "gradient_boosting", "learning_rate": 1.5},
            "learning_rate must be at most 1",
        ),
        (
            "regression",
            {"algorithm": "gradient_boosting", "max_iter": 0},
            "max_iter must be an integer between 1 and 10000",
        ),
        (
            "regression",
            {"algorithm": "gradient_boosting", "max_iter": 10.5},
            "max_iter must be an integer",
        ),
        (
            "classification",
            {"algorithm": "auto", "max_leaf_nodes": 1},
            "max_leaf_nodes must be an integer between 2 and 4096",
        ),
        (
            "regression",
            {"algorithm": "gradient_boosting", "l2_regularization": -0.1},
            "l2_regularization must be a finite number 0 or greater",
        ),
        (
            "regression",
            {"algorithm": "gradient_boosting", "early_stopping": "yes"},
            "early_stopping must be true, false, or 'auto'",
        ),
        (
            "regression",
            {"algorithm": "neural_network", "early_stopping": "auto"},
            "early_stopping must be true or false",
        ),
        (
            "regression",
            {"algorithm": "neural_network", "hidden_layer_sizes": []},
            "hidden_layer_sizes must be a list of 1 to 5 integers",
        ),
        (
            "regression",
            {"algorithm": "neural_network", "hidden_layer_sizes": 64},
            "hidden_layer_sizes must be a list",
        ),
        (
            "regression",
            {"algorithm": "neural_network", "hidden_layer_sizes": [64, 0]},
            "hidden_layer_sizes must be a list",
        ),
        (
            "regression",
            {"algorithm": "neural_network", "hidden_layer_sizes": [True]},
            "hidden_layer_sizes must be a list",
        ),
        (
            "classification",
            {"algorithm": "neural_network", "alpha": -1},
            "alpha must be a finite number 0 or greater",
        ),
        (
            "classification",
            {"algorithm": "neural_network", "max_iter": True},
            "max_iter must be an integer",
        ),
        ("classification", {"algorithm": None}, "Unsupported algorithm None"),
        ("classification", {"algorithm": ["auto"]}, "Unsupported algorithm"),
    ],
)
def test_new_algorithm_specs_are_validated(
    task_type: str, spec: dict[str, object], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        _estimator(_linear_manifest(task_type, **spec), _linear_frame(), ["amount", "category"])


def test_neural_network_early_stopping_keeps_string_classes() -> None:
    row_count = 90
    frame = pd.DataFrame(
        {
            "amount": [float(index) for index in range(row_count)],
            "category": ["a" if index % 2 else "b" for index in range(row_count)],
        }
    )
    target = pd.Series(
        ["low" if index < 30 else "mid" if index < 60 else "high" for index in range(row_count)]
    )
    pipeline, _ = _estimator(
        _linear_manifest("classification", algorithm="neural_network"),
        frame,
        ["amount", "category"],
    )
    _fit(pipeline, frame, target)
    model = pipeline.named_steps["model"]
    assert model.validation_scores_  # early stopping scored a held-out split
    assert list(pipeline.classes_) == ["high", "low", "mid"]
    probabilities = pipeline.predict_proba(frame)
    assert np.allclose(probabilities.sum(axis=1), 1.0)
    predicted = pipeline.predict(frame)
    assert set(predicted) <= {"high", "low", "mid"}
    assert list(predicted) == list(pipeline.classes_[probabilities.argmax(axis=1)])


def test_iterative_estimators_report_their_per_iteration_curves() -> None:
    from lodge_model_runner.__main__ import _fit, _metric_history

    rows = 80
    frame = pd.DataFrame(
        {
            "amount": [float(index % 13) for index in range(rows)],
            "category": ["a" if index % 2 else "b" for index in range(rows)],
        }
    )
    frame["target"] = frame["amount"] * 2.0
    for algorithm, expected in (
        ("neural_network", {"training_loss", "validation_score"}),
        ("gradient_boosting", {"training_score", "validation_score"}),
        ("ridge", set()),
    ):
        spec = {"algorithm": algorithm}
        if algorithm != "ridge":
            spec.update(max_iter=30, early_stopping=True)
        pipeline, _ = _estimator(
            _linear_manifest("regression", **spec), frame, ["amount", "category"]
        )
        _fit(pipeline, frame[["amount", "category"]], frame["target"])
        history, skipped = _metric_history(pipeline)
        assert {point["name"] for point in history} == expected
        assert skipped == 0
        for point in history:
            assert point["step"] >= 0 and isinstance(point["value"], float)
