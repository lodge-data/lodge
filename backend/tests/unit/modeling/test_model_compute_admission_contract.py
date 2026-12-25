from __future__ import annotations

from types import SimpleNamespace

import pytest

from backend.modules.modeling.compute_admission import (
    ComputeAdmissionError,
    validate_model_runner_contract,
)


def _model(training_spec: dict) -> SimpleNamespace:
    return SimpleNamespace(training_spec=training_spec)


def _profile(
    *,
    runner_kind: str,
    code_id: str = "azureml:training-code:12",
    environment_id: str = "azureml:training-env:8",
) -> SimpleNamespace:
    return SimpleNamespace(
        runner_kind=runner_kind,
        code_id=code_id,
        environment_id=environment_id,
    )


def test_no_code_models_require_builtin_runner() -> None:
    validate_model_runner_contract(_model({}), _profile(runner_kind="builtin_tabular"))

    with pytest.raises(ComputeAdmissionError, match="builtin_tabular") as rejected:
        validate_model_runner_contract(
            _model({"mode": "no_code"}),
            _profile(runner_kind="approved_custom"),
        )
    assert rejected.value.code == "runner_kind_mismatch"


def test_code_models_require_exact_approved_assets() -> None:
    model = _model(
        {
            "mode": "code",
            "code_reference": "azureml:training-code:12",
            "environment_reference": "azureml:training-env:8",
        }
    )
    validate_model_runner_contract(model, _profile(runner_kind="approved_custom"))

    with pytest.raises(ComputeAdmissionError, match="approved compute profile") as rejected:
        validate_model_runner_contract(
            model,
            _profile(runner_kind="approved_custom", code_id="azureml:other-code:1"),
        )
    assert rejected.value.code == "custom_runner_not_approved"


def test_unknown_development_mode_is_rejected() -> None:
    with pytest.raises(ComputeAdmissionError, match="development mode") as rejected:
        validate_model_runner_contract(
            _model({"mode": "untrusted"}),
            _profile(runner_kind="approved_custom"),
        )
    assert rejected.value.code == "training_mode_invalid"
