"""Limits for worker-backed operation functions."""

import uuid

import pytest

from backend.models.automation import Function
from backend.modules.managed_pipelines import function_subprocess
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.operations.operation_types import _validate_adapter_config

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("seconds", [44, 421, True, "120", 120.0])
def test_operation_rejects_invalid_runtime(seconds: object) -> None:
    with pytest.raises(OperationValidationError, match="max_runtime_seconds"):
        _validate_adapter_config(
            "function", {"function_id": str(uuid.uuid4()), "max_runtime_seconds": seconds}
        )


@pytest.mark.parametrize("seconds", [45, 120, 420])
def test_runtime_reaches_sandbox_cpu_and_wall_limits(
    seconds: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    _validate_adapter_config(
        "function", {"function_id": str(uuid.uuid4()), "max_runtime_seconds": seconds}
    )
    function = Function(
        project_id=uuid.uuid4(), name="solver", source_code="def run(context): pass"
    )
    captured = {}

    class Captured(Exception):
        pass

    def capture(args, env, **kwargs):
        captured.update(args=args, timeout=kwargs["timeout"])
        raise Captured

    monkeypatch.setattr(function_subprocess, "_run_function_subprocess", capture)
    with pytest.raises(Captured):
        function_subprocess._execute_function_subprocess(
            function, {"inputs": []}, set(), runtime_seconds=seconds
        )
    args = captured["args"]
    assert int(args[args.index("--cpu-seconds") + 1]) == seconds
    assert captured["timeout"] == seconds
