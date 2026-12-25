"""The GPU runner installer served at /api/model-runners/install.sh."""

from __future__ import annotations

import re
import shutil
import subprocess

import pytest

from backend.modules.modeling.runner_host_package import INSTALL_SCRIPT_PATH

BASH = shutil.which("bash")
pytestmark = pytest.mark.skipif(BASH is None, reason="bash is not installed")


def _pattern(name: str) -> str:
    match = re.search(rf"^{name}='([^']*)'$", INSTALL_SCRIPT_PATH.read_text(), re.MULTILINE)
    assert match, f"{name} is not defined in the installer"
    return match.group(1)


def _bash_matches(pattern: str, value: str) -> bool:
    result = subprocess.run(
        [BASH, "-c", 'p="$1"; [[ "$2" =~ $p ]]', "_", pattern, value],
        check=False,
    )
    return result.returncode == 0


def test_installer_is_valid_bash() -> None:
    result = subprocess.run([BASH, "-n", str(INSTALL_SCRIPT_PATH)], capture_output=True, text=True)

    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    "origin",
    [
        "https://app.lodgeplatform.com",
        "https://lodge.example.com:8443",
        "http://localhost:5742",
        "http://[::1]:8000",
    ],
)
def test_installer_accepts_a_bare_origin(origin: str) -> None:
    assert _bash_matches(_pattern("ORIGIN_PATTERN"), origin)


@pytest.mark.parametrize(
    "origin",
    [
        "https://a.com/path",
        "https://user@a.com",
        "https://a.com?x=1",
        "https://a.com%2f",
        "https://a.com bad",
    ],
)
def test_installer_refuses_anything_but_an_origin(origin: str) -> None:
    # ExecStart is written from the origin, so a path, credentials, or '%' must never pass.
    assert not _bash_matches(_pattern("ORIGIN_PATTERN"), origin)


def test_installer_token_pattern_matches_issued_tokens_only() -> None:
    pattern = _pattern("TOKEN_PATTERN")

    assert _bash_matches(pattern, "lmr_" + "a1" * 24)
    assert not _bash_matches(pattern, "lmr_" + "a1" * 23)
    assert not _bash_matches(pattern, "lak_" + "a1" * 24)


def test_service_loads_the_protected_environment_only_for_inference() -> None:
    source = INSTALL_SCRIPT_PATH.read_text()
    assert '[[ -z "$inference_config" ]] || inference_env_directive="EnvironmentFile=' in source
    unit = source.split('cat >"$UNIT_FILE" <<UNIT', 1)[1].split("\nUNIT", 1)[0]
    assert "$inference_env_directive" in unit
    assert "EnvironmentFile=" not in unit


@pytest.mark.parametrize(
    ("path", "valid"),
    [
        ("/var/lib/lodge-runner/work/gpu.lock", True),
        ("/etc/lodge-runner/inference.json", True),
        ("relative/path", False),
        ("/tmp/../etc/passwd", False),
        ("/tmp/a;touch", False),
        ("/tmp/a $(touch /tmp/b)", False),
    ],
)
def test_inference_paths_cannot_inject_systemd_arguments(path: str, valid: bool) -> None:
    source = INSTALL_SCRIPT_PATH.read_text()
    function = source.split("validate_config_path() {", 1)[1].split("\n}", 1)[0]
    script = "set -e\nfail() { exit 1; }\nvalidate_config_path() {" + function + "\n}\n"
    result = subprocess.run([BASH, "-c", script + 'validate_config_path "$1"', "_", path])
    assert (result.returncode == 0) is valid
