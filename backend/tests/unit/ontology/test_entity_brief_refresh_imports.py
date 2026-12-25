"""Preparing cards must not pull the API package into worker registration."""

from __future__ import annotations

import subprocess
import sys

import pytest

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("module", ["backend.modules.managed_pipelines", "backend.workers"])
def test_cold_worker_imports_complete_without_api_registration_cycles(module: str) -> None:
    result = subprocess.run(
        [sys.executable, "-c", f"import {module}; print('Imports complete')"],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "Imports complete" in result.stdout
