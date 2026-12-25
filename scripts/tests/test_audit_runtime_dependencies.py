"""Exercise the audit entry point with an isolated advisory-service substitute."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SOURCE = Path(__file__).resolve().parents[1] / "security/audit-runtime-dependencies.py"
LOCKS = (
    "backend/requirements.lock",
    "docker/app-ide/requirements.lock",
    "services/lodge_model_runner/requirements.lock",
    "services/lodge_runner_host/requirements.lock",
    "services/lodge_model_serving/requirements.lock",
)


@pytest.fixture
def audit_repo(tmp_path):
    (tmp_path / "scripts/security").mkdir(parents=True)
    shutil.copyfile(SOURCE, tmp_path / "scripts/security/audit-runtime-dependencies.py")
    for relative in LOCKS:
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("example==2.0\n")
    (tmp_path / "backend/.pip-audit-ignore").write_text("# Existing exception\nCVE-example\n")
    # A floating requirements file would hide the vulnerable shipped version.
    (tmp_path / "backend/requirements.txt").write_text("example>=2.0\n")
    (tmp_path / "pip_audit.py").write_text(
        "import pathlib, sys\n"
        "assert pathlib.Path.cwd() == pathlib.Path(__file__).parent\n"
        "args = sys.argv[1:]\n"
        "assert '--no-deps' in args and '--disable-pip' in args and '--strict' in args\n"
        "assert args[args.index('--ignore-vuln') + 1] == 'CVE-example'\n"
        "pins = pathlib.Path(args[args.index('-r') + 1]).read_text()\n"
        "assert 'en-core-web-sm @' not in pins\n"
        "print(pins, end='')\n"
        "raise SystemExit(1 if 'example==1.0' in pins else 0)\n"
    )
    return tmp_path


def run_audit(root):
    return subprocess.run(
        [sys.executable, str(root / "scripts/security/audit-runtime-dependencies.py")],
        env={**os.environ, "PYTHONPATH": str(root)},
        capture_output=True,
        text=True,
        check=False,
    )


def test_shipped_vulnerability_fails_even_when_floating_requirements_are_clean(audit_repo):
    (audit_repo / LOCKS[2]).write_text("example==1.0\n")
    result = run_audit(audit_repo)
    assert result.returncode == 1
    assert "example==1.0" in result.stdout
    assert all(f"Auditing {relative}" in result.stdout for relative in LOCKS)


def test_missing_runtime_is_incomplete_and_does_not_skip_other_runtimes(audit_repo):
    (audit_repo / LOCKS[0]).unlink()
    result = run_audit(audit_repo)
    assert result.returncode == 2
    assert "Missing runtime lock: backend/requirements.lock" in result.stderr
    assert result.stdout.count("example==2.0") == len(LOCKS) - 1


def test_pinned_model_artifact_does_not_hide_a_clean_package_audit(audit_repo):
    with (audit_repo / LOCKS[0]).open("a") as lock:
        lock.write("en-core-web-sm @ https://example.invalid/model.whl\n")
    result = run_audit(audit_repo)
    assert result.returncode == 0
    assert result.stdout.count("example==2.0") == len(LOCKS)
