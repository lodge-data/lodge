"""A healthy old frontend must not count as a completed UI rollout."""
from __future__ import annotations

import hashlib
import os
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "deploy/verify-frontend-release.sh"


@pytest.mark.parametrize(
    ("body", "docker_status", "curl_status", "success"),
    [("new frontend", 0, 0, True), ("old frontend", 0, 0, False),
     ("new frontend", 1, 0, False), ("new frontend", 0, 22, False)],
)
def test_checks_the_served_entry_point_against_the_image(
    tmp_path: Path, body: str, docker_status: int, curl_status: int, success: bool,
) -> None:
    expected = hashlib.sha256(b"new frontend").hexdigest()
    docker = tmp_path / "docker"
    docker.write_text(f"#!/bin/sh\nprintf '%s\\n' '{expected}'\nexit {docker_status}\n")
    curl = tmp_path / "curl"
    curl.write_text(f"#!/bin/sh\nprintf '%s' '{body}'\nexit {curl_status}\n")
    docker.chmod(0o755)
    curl.chmod(0o755)
    result = subprocess.run(
        ["bash", str(SCRIPT), "registry/app:verified", "lodge.example"],
        env={**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}"},
        capture_output=True, text=True, check=False,
    )
    assert (result.returncode == 0) is success, result.stdout + result.stderr
    if body == "old frontend":
        assert "Frontend release mismatch" in result.stderr
