"""Production runtime environment guard tests."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

VALIDATOR = Path(__file__).parents[4] / "scripts" / "lib" / "validate-runtime-env.sh"


def _validate(tmp_path: Path, *, env_text: str, enabled: set[str]) -> subprocess.CompletedProcess:
    env_file = tmp_path / ".env"
    env_file.write_text(env_text)
    enabled_services = " ".join(sorted(enabled))
    script = f"""
set -euo pipefail
source {VALIDATOR}
log() {{ printf '%s\\n' "$*" >&2; }}
runtime_service_enabled() {{ [[ " {enabled_services} " == *" $1 "* ]]; }}
validate_runtime_env "$LODGE_TEST_ENV_FILE"
"""
    return subprocess.run(
        ["bash", "-c", script],
        env={**os.environ, "LODGE_TEST_ENV_FILE": str(env_file)},
        capture_output=True,
        text=True,
        check=False,
    )


def test_enabled_public_services_require_all_origins(tmp_path: Path) -> None:
    result = _validate(
        tmp_path,
        enabled={"app-ide", "realtime"},
        env_text=(
            "LODGE_FRONTEND_URL=https://lodge.example\n"
            "LODGE_APP_IDE_PUBLIC_ORIGIN=https://ide.lodge.example\n"
        ),
    )

    assert result.returncode == 1
    assert "LODGE_REALTIME_HOCUSPOCUS_WS_URL is required" in result.stderr


def test_same_origin_realtime_configuration_passes(tmp_path: Path) -> None:
    result = _validate(
        tmp_path,
        enabled={"app-ide", "realtime"},
        env_text=(
            "LODGE_FRONTEND_URL=https://lodge.example\n"
            "LODGE_APP_IDE_PUBLIC_ORIGIN=https://ide.lodge.example\n"
            "LODGE_REALTIME_HOCUSPOCUS_WS_URL=same-origin\n"
            "LODGE_REALTIME_SERVICE_TOKEN=aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\n"
        ),
    )

    assert result.returncode == 0, result.stderr


def test_disabled_services_do_not_require_unrelated_origins(tmp_path: Path) -> None:
    result = _validate(tmp_path, enabled=set(), env_text="")

    assert result.returncode == 0, result.stderr


def test_realtime_requires_its_service_token(tmp_path: Path) -> None:
    """A realtime server that cannot authenticate to the API never ships.

    Tenants with collaboration limits refuse every connection the API cannot
    attribute to the trusted realtime service, so a missing token breaks
    every collaborative document in those tenants.
    """
    result = _validate(
        tmp_path,
        enabled={"realtime"},
        env_text=("LODGE_REALTIME_HOCUSPOCUS_WS_URL=same-origin\nLODGE_REALTIME_SERVICE_TOKEN=\n"),
    )

    assert result.returncode == 1
    assert "LODGE_REALTIME_SERVICE_TOKEN is required" in result.stderr
