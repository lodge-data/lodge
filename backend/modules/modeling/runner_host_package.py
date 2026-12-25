"""The self-hosted runner host as Lodge serves it to a customer's GPU machine.

The installer (``runner_install.sh``) downloads this archive with the runner's
own token, so only a registered, enabled runner of some tenant can fetch it.
The archive holds the runner, its pinned requirements, and the source closure
needed to serve standard models. Tests and caches are left out. It is built once
per process and is byte-for-byte reproducible from the same sources.
"""

from __future__ import annotations

import ast
import gzip
import hashlib
import io
import json
import tarfile
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from backend.scripts.ops.package_standard_runtime import runtime_archive, verify_runtime_archive

PACKAGE_NAME = "lodge_runner_host"
REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
INSTALL_SCRIPT_PATH = Path(__file__).with_name("runner_install.sh")
STANDARD_RUNTIME_MANIFEST = (
    REPOSITORY_ROOT / "backend/modules/modeling/standard_runtime_sources.json"
)


class RunnerHostPackageUnavailable(RuntimeError):
    """This deployment does not carry the runner host sources."""


@dataclass(frozen=True)
class RunnerHostPackage:
    archive: bytes
    sha256: str
    version: str


def _package_files(package_dir: Path) -> list[Path]:
    files = sorted(package_dir.glob("*.py"))
    lock = package_dir / "requirements.lock"
    if not files or not lock.is_file():
        raise RunnerHostPackageUnavailable(
            f"{package_dir} does not hold the runner host sources and requirements.lock"
        )
    return [*files, lock]


def _declared_version(init_file: Path) -> str:
    tree = ast.parse(init_file.read_text(encoding="utf-8"), filename=str(init_file))
    for node in tree.body:
        if (
            isinstance(node, ast.Assign)
            and any(isinstance(t, ast.Name) and t.id == "__version__" for t in node.targets)
            and isinstance(node.value, ast.Constant)
            and isinstance(node.value.value, str)
        ):
            return node.value.value
    raise RunnerHostPackageUnavailable(f"{init_file} declares no __version__")


def build_runner_host_package(
    package_dir: Path, *, runtime_root: Path | None = None
) -> RunnerHostPackage:
    """Archive the runner host deterministically: fixed order, owner, mode, and time."""

    if not package_dir.is_dir():
        raise RunnerHostPackageUnavailable(f"{package_dir} is not present in this deployment")
    buffer = io.BytesIO()
    with gzip.GzipFile(fileobj=buffer, mode="wb", mtime=0) as compressed:
        with tarfile.open(fileobj=compressed, mode="w", format=tarfile.PAX_FORMAT) as archive:
            files = [
                (path.read_bytes(), f"{PACKAGE_NAME}/{path.name}")
                for path in _package_files(package_dir)
            ]
            if runtime_root is not None:
                try:
                    manifest = json.loads(STANDARD_RUNTIME_MANIFEST.read_text())
                    prebuilt = package_dir / "standard_runtime.tar.gz"
                    runtime = (
                        prebuilt.read_bytes()
                        if prebuilt.is_file()
                        else runtime_archive(runtime_root, manifest)
                    )
                    verify_runtime_archive(runtime, manifest)
                except (OSError, ValueError, tarfile.TarError) as exc:
                    raise RunnerHostPackageUnavailable(
                        "Reviewed standard model runtime source is unavailable"
                    ) from exc
                files.append((runtime, f"{PACKAGE_NAME}/standard_runtime.tar.gz"))
            for data, name in files:
                info = tarfile.TarInfo(name)
                info.size = len(data)
                info.mode = 0o644
                info.mtime = 0
                info.uid = info.gid = 0
                info.uname = info.gname = "root"
                archive.addfile(info, io.BytesIO(data))
    payload = buffer.getvalue()
    return RunnerHostPackage(
        archive=payload,
        sha256=hashlib.sha256(payload).hexdigest(),
        version=_declared_version(package_dir / "__init__.py"),
    )


@lru_cache(maxsize=1)
def runner_host_package() -> RunnerHostPackage:
    return build_runner_host_package(
        REPOSITORY_ROOT / "services" / PACKAGE_NAME, runtime_root=REPOSITORY_ROOT
    )


def runner_install_script() -> str:
    return INSTALL_SCRIPT_PATH.read_text(encoding="utf-8")


__all__ = [
    "PACKAGE_NAME",
    "RunnerHostPackage",
    "RunnerHostPackageUnavailable",
    "build_runner_host_package",
    "runner_host_package",
    "runner_install_script",
]
