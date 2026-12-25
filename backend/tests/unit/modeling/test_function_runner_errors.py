"""Caller-visible diagnostics for governed function failures."""

from __future__ import annotations

import errno
import json
import signal
import subprocess
import uuid
from pathlib import Path

import pytest

import backend.modules.managed_pipelines.function_subprocess as function_subprocess
from backend.core.functions._function_runner import _write_error
from backend.core.transforms.runners.errors import format_user_error, read_runner_error
from backend.models.automation import Function
from backend.modules.managed_pipelines.function_policy import _allowed_import_roots
from backend.modules.managed_pipelines.function_subprocess import _execute_function_subprocess
from backend.modules.managed_pipelines.service import ManagedPipelineValidationError

pytestmark = pytest.mark.unit


def _function() -> Function:
    return Function(
        id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        name="Diagnostic function",
        source_code="def run(context):\n    return {'outputs': []}\n",
    )


def test_function_manifest_serialization_failure_is_actionable() -> None:
    function = Function(
        id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        name="Invalid manifest",
        source_code=(
            "def run(context):\n"
            "    return {'outputs': [{'asset_kind': {'not-json-serializable'}}]}\n"
        ),
    )

    with pytest.raises(ManagedPipelineValidationError) as excinfo:
        _execute_function_subprocess(function, {"inputs": []}, _allowed_import_roots([]))

    message = str(excinfo.value)
    assert message == "function execution failed: TypeError during manifest_write"
    assert "see server logs" not in message


def test_function_os_error_surfaces_safe_stage_and_errno_only(tmp_path: Path) -> None:
    error_path = tmp_path / "error.json"
    _write_error(
        str(error_path),
        OSError(errno.ENOSPC, "runtime-secret-must-not-surface"),
        failure_stage="manifest_write",
    )

    message = format_user_error("function execution failed", read_runner_error(error_path))

    assert message == "function execution failed: OSError during manifest_write [ENOSPC]"
    assert "runtime-secret-must-not-surface" not in message


def test_function_error_metadata_rejects_planted_values(tmp_path: Path) -> None:
    error_path = tmp_path / "error.json"
    error_path.write_text(
        json.dumps(
            {
                "exception_type": "OSError",
                "frames": [],
                "failure_stage": "manifest_write secret=value",
                "error_code": "ENOSPC secret=value",
            }
        )
    )

    message = format_user_error("function execution failed", read_runner_error(error_path))

    assert message == "function execution failed: OSError"
    assert "secret=value" not in message


@pytest.mark.parametrize("returncode", [-signal.SIGXCPU, 128 + signal.SIGXCPU])
def test_function_cpu_limit_signal_is_actionable(
    monkeypatch: pytest.MonkeyPatch,
    returncode: int,
) -> None:
    monkeypatch.setattr(
        function_subprocess,
        "_run_function_subprocess",
        lambda *args, **kwargs: subprocess.CompletedProcess(  # noqa: ARG005
            args=[], returncode=returncode, stdout="", stderr=""
        ),
    )

    with pytest.raises(ManagedPipelineValidationError) as excinfo:
        _execute_function_subprocess(_function(), {"inputs": []}, _allowed_import_roots([]))

    assert str(excinfo.value) == (
        "Diagnostic function used all 30 seconds of processing time a run is allowed and "
        "was stopped. Make it do less work per run, for example by processing fewer rows "
        "or days at a time."
    )


@pytest.mark.parametrize(
    ("signal_number", "expected"),
    [
        (signal.SIGXFSZ, "tried to write more than the 528 MB a run is allowed"),
        (signal.SIGKILL, "needed more than the 512 MB of memory a run is allowed"),
        (signal.SIGTERM, "stopped unexpectedly before it finished"),
    ],
)
def test_function_signal_exits_name_the_function_and_limit_without_signal_jargon(
    monkeypatch: pytest.MonkeyPatch,
    signal_number: int,
    expected: str,
) -> None:
    monkeypatch.setattr(
        function_subprocess,
        "_run_function_subprocess",
        lambda *args, **kwargs: subprocess.CompletedProcess(  # noqa: ARG005
            args=[], returncode=-signal_number, stdout="", stderr=""
        ),
    )

    with pytest.raises(ManagedPipelineValidationError) as excinfo:
        _execute_function_subprocess(_function(), {"inputs": []}, _allowed_import_roots([]))

    message = str(excinfo.value)
    assert message.startswith("Diagnostic function ")
    assert expected in message
    assert "SIG" not in message
