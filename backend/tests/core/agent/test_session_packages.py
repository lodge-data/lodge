from __future__ import annotations

import json
import uuid
from pathlib import Path

import pytest

from backend.core.agent.run_python import session_packages
from backend.core.agent.run_python.session_executor import validate_session_code


@pytest.fixture
def package_session(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("LODGE_AGENT_SESSION_ROOT", str(tmp_path))

    def install(requirements: list[str], *, target: Path, cancel_event=None) -> str:
        target.mkdir()
        (target / "example.py").write_text("answer = 42\n", encoding="utf-8")
        (target / "os.py").write_text("", encoding="utf-8")
        return "locked"

    monkeypatch.setattr(session_packages, "prepare_environment", install)
    return uuid.uuid4()


def test_installs_additively_and_stages_a_fresh_environment(package_session, tmp_path: Path):
    first = session_packages.install_session_packages(package_session, ["example==1"])
    assert first["requirements"] == ["example==1"]
    staged = tmp_path / "first"
    assert session_packages.stage_session_packages(package_session, staged) == ["example", "os"]
    (staged / "example.py").write_text("changed", encoding="utf-8")

    second = session_packages.install_session_packages(package_session, ["another>=2"])
    assert second["requirements"] == ["example==1", "another>=2"]
    staged_again = tmp_path / "second"
    session_packages.stage_session_packages(package_session, staged_again)
    assert (staged_again / "example.py").read_text(encoding="utf-8") == "answer = 42\n"
    root = tmp_path / f"{package_session}.packages"
    assert len(list(root.glob("env-*"))) == 1


def test_failed_install_preserves_existing_environment(package_session, monkeypatch, tmp_path):
    session_packages.install_session_packages(package_session, ["example==1"])

    def fail(*args, **kwargs):
        raise ValueError("resolution failed")

    monkeypatch.setattr(session_packages, "prepare_environment", fail)
    with pytest.raises(ValueError, match="resolution failed"):
        session_packages.install_session_packages(package_session, ["another"])
    assert session_packages.stage_session_packages(package_session, tmp_path / "staged")


def test_failed_audit_does_not_publish_package_environment(package_session, tmp_path):
    session_packages.install_session_packages(package_session, ["example==1"])

    def refuse(_manifest):
        raise ValueError("audit unavailable")

    with pytest.raises(ValueError, match="audit unavailable"):
        session_packages.install_session_packages(
            package_session, ["another"], before_publish=refuse
        )
    root = tmp_path / f"{package_session}.packages"
    assert json.loads((root / "manifest.json").read_text())["requirements"] == ["example==1"]
    assert len(list(root.glob("env-*"))) == 1


def test_package_names_cannot_allow_blocked_standard_library_imports():
    validate_session_code("import example", package_roots=frozenset({"example"}))
    with pytest.raises(ValueError, match="os"):
        validate_session_code("import os", package_roots=frozenset({"os"}))


def test_rejects_corrupt_environment_path_before_removing_anything(package_session, tmp_path):
    root = tmp_path / f"{package_session}.packages"
    root.mkdir()
    (root / "manifest.json").write_text(json.dumps({"environment": "env-../../other"}))
    with pytest.raises(ValueError, match="invalid session package environment"):
        session_packages.install_session_packages(package_session, ["example"])
