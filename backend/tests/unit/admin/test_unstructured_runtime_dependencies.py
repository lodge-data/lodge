"""Runtime dependency guards for Unstructured extraction."""

import hashlib
import importlib.metadata
import os
import stat
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit


def test_spacy_model_is_locked_for_unstructured_text_partitioning() -> None:
    """Workers must not download NLP assets after dropping root privileges."""
    backend_root = Path(__file__).resolve().parents[3]
    lockfile = (backend_root / "requirements.lock").read_text()

    wheel = backend_root / "vendor/en_core_web_sm-3.8.0-py3-none-any.whl"
    digest = "1932429db727d4bff3deed6b34cfc05df17794f4a52eeb26cf8928f7c1a0fb85"
    assert hashlib.sha256(wheel.read_bytes()).hexdigest() == digest
    assert "./backend/vendor/" + wheel.name in lockfile
    repo = backend_root.parent
    for dockerfile in (repo / "Dockerfile", repo / "docker/sandbox-runner/Dockerfile"):
        build = dockerfile.read_text()
        assert f"COPY backend/vendor/{wheel.name} ./backend/vendor/" in build
        assert f'{digest}  backend/vendor/{wheel.name}" | sha256sum -c -' in build


def _locked_version(package: str) -> str:
    lock = Path(__file__).resolve().parents[3] / "requirements.lock"
    (pin,) = (line for line in lock.read_text().splitlines() if line.startswith(f"{package}=="))
    return pin.split("==", 1)[1].split()[0]


def test_unstructured_compatibility_wheel_uses_patched_filelock() -> None:
    backend_root = Path(__file__).resolve().parents[3]
    wheel = backend_root / "vendor/unstructured-0.27.5-py3-none-any.whl"
    assert hashlib.sha256(wheel.read_bytes()).hexdigest() == (
        "8dfaff08f7ccef8b845e8200d74053585f0f18434e6f9c65ea811d06d25c5225"
    )
    with zipfile.ZipFile(wheel) as archive:
        metadata = archive.read("unstructured-0.27.5.dist-info/METADATA").decode()
    assert "Requires-Dist: filelock<5.0.0,>=4.2.6" in metadata
    assert importlib.metadata.version("filelock") == _locked_version("filelock")


def test_compatibility_wheel_builder_rejects_an_unverified_source(tmp_path: Path) -> None:
    builder = Path(__file__).resolve().parents[3] / "vendor/rebuild_unstructured_wheel.py"
    source = tmp_path / "unexpected.whl"
    source.write_bytes(b"not the verified upstream wheel")
    output = tmp_path / "patched.whl"
    result = subprocess.run(
        [sys.executable, str(builder), str(source), str(output)], capture_output=True, check=False
    )
    assert result.returncode != 0
    assert not output.exists()


def test_unstructured_model_install_path_works_with_the_patched_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from unstructured.nlp import tokenize

    model = object()
    installed = False

    def load(*_args, **_kwargs):
        if not installed:
            raise OSError("model not installed")
        return model

    def install():
        nonlocal installed
        installed = True

    monkeypatch.setattr(tokenize, "_INSTALL_LOCK_PATH", str(tmp_path / "model.lock"))
    monkeypatch.setattr(tokenize.spacy, "load", load)
    monkeypatch.setattr(tokenize, "_install_spacy_model", install)
    assert tokenize._load_spacy_model() is model
    assert installed


def test_filelock_still_excludes_another_process(tmp_path: Path) -> None:
    from filelock import FileLock

    lock_path = tmp_path / "model.lock"
    code = (
        "from filelock import FileLock, Timeout\n"
        "import sys\n"
        "try:\n"
        "    with FileLock(sys.argv[1], timeout=0.2): pass\n"
        "except Timeout:\n"
        "    raise SystemExit(0)\n"
        "raise SystemExit(1)\n"
    )
    with FileLock(lock_path, timeout=1):
        blocked = subprocess.run(
            [sys.executable, "-c", code, str(lock_path)],
            timeout=10,
            capture_output=True,
            check=False,
        )
    assert blocked.returncode == 0, blocked.stderr.decode()
    with FileLock(lock_path, timeout=1):
        pass


@pytest.mark.skipif(os.name == "nt", reason="Unix hard-link and file-mode regression")
def test_filelock_does_not_truncate_or_chmod_an_existing_hard_link(tmp_path: Path) -> None:
    from filelock import FileLock

    victim = tmp_path / "protected"
    victim.write_text("preserve this content")
    victim.chmod(0o600)
    lock_path = tmp_path / "model.lock"
    os.link(victim, lock_path)
    with FileLock(lock_path, timeout=1, mode=0o666):
        pass
    assert victim.read_text() == "preserve this content"
    assert stat.S_IMODE(victim.stat().st_mode) == 0o600
