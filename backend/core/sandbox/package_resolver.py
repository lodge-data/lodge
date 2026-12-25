"""Resolve and stage Python packages without executing package build hooks."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path

from packaging.requirements import InvalidRequirement, Requirement
from packaging.version import InvalidVersion, Version

from backend.core.sandbox.package_requirements import parse_requirements
from backend.core.sandbox.process_control import run_cancellable_subprocess

_INDEX = "https://pypi.org/simple"
_RESOLUTION_TIMEOUT_SECONDS = 120
_INSTALL_TIMEOUT_SECONDS = 180
_MAX_LOCK_BYTES = 4 * 1024 * 1024


class PackageResolutionError(RuntimeError):
    """A package environment could not be resolved or installed."""


def _validate_lock(lock: str) -> None:
    if not lock or len(lock.encode("utf-8")) > _MAX_LOCK_BYTES:
        raise PackageResolutionError("invalid package lock")
    logical_lines = lock.replace("\\\n", " ").splitlines()
    if not logical_lines:
        raise PackageResolutionError("invalid package lock")
    for line in logical_lines:
        fields = re.split(r"\s+--hash=", line.strip())
        if len(fields) < 2 or not all(
            re.fullmatch(r"sha256:[0-9a-f]{64}", value.strip()) for value in fields[1:]
        ):
            raise PackageResolutionError("package lock must contain SHA-256 hashes")
        try:
            requirement = Requirement(fields[0])
            specifiers = list(requirement.specifier)
            if requirement.url or len(specifiers) != 1 or specifiers[0].operator != "==":
                raise PackageResolutionError("package lock must use exact registry versions")
            Version(specifiers[0].version)
        except (InvalidRequirement, InvalidVersion) as exc:
            raise PackageResolutionError("invalid package lock requirement") from exc


def _run_uv(
    arguments: list[str],
    *,
    directory: Path,
    timeout: int,
    cancel_event: threading.Event | None = None,
) -> None:
    executable = shutil.which("uv")
    if executable is None:
        raise PackageResolutionError("the package resolver is unavailable")
    # Do not pass the application's secrets, uv configuration, proxy settings,
    # or index overrides into the package resolver.
    env = {
        "PATH": os.defpath,
        "HOME": str(directory),
        "UV_NO_PROGRESS": "1",
        "UV_NO_CACHE": "1",
        "UV_PYTHON_DOWNLOADS": "never",
    }
    try:
        result = run_cancellable_subprocess(
            [executable, "--no-config", *arguments],
            cwd=str(directory),
            env=env,
            timeout=timeout,
            cancel_event=cancel_event,
        )
    except subprocess.TimeoutExpired as exc:
        raise PackageResolutionError("package resolution timed out") from exc
    except OSError as exc:
        raise PackageResolutionError("the package resolver could not start") from exc
    if result.returncode:
        raise PackageResolutionError(result.stderr.strip() or "package resolution failed")


def resolve_requirements(
    requirements: list[str], *, python: str, cancel_event: threading.Event | None = None
) -> str:
    """Produce a hash-pinned lock for registry packages and dependencies."""
    parsed = parse_requirements(requirements)
    if not parsed:
        return ""
    with tempfile.TemporaryDirectory(prefix="lodge-package-resolve-") as tmp:
        directory = Path(tmp)
        source = directory / "requirements.in"
        lock = directory / "requirements.lock"
        source.write_text("\n".join(map(str, parsed)) + "\n", encoding="utf-8")
        _run_uv(
            [
                "pip",
                "compile",
                "--python",
                python,
                "--index-url",
                _INDEX,
                "--generate-hashes",
                "--no-header",
                "--no-annotate",
                "--only-binary",
                ":all:",
                "-o",
                str(lock),
                str(source),
            ],
            directory=directory,
            timeout=_RESOLUTION_TIMEOUT_SECONDS,
            cancel_event=cancel_event,
        )
        if lock.stat().st_size > _MAX_LOCK_BYTES:
            raise PackageResolutionError("resolved package lock is too large")
        contents = lock.read_text(encoding="utf-8")
        _validate_lock(contents)
        return contents


def install_locked_requirements(
    lock: str, *, python: str, target: Path, cancel_event: threading.Event | None = None
) -> None:
    """Install a hash-pinned lock into a new, caller-owned package directory."""
    _validate_lock(lock)
    if target.exists():
        raise PackageResolutionError("package target already exists")
    with tempfile.TemporaryDirectory(prefix="lodge-package-install-") as tmp:
        directory = Path(tmp)
        lock_path = directory / "requirements.lock"
        lock_path.write_text(lock, encoding="utf-8")
        try:
            _run_uv(
                [
                    "pip",
                    "install",
                    "--python",
                    python,
                    "--index-url",
                    _INDEX,
                    "--require-hashes",
                    "--only-binary",
                    ":all:",
                    "--target",
                    str(target),
                    "-r",
                    str(lock_path),
                ],
                directory=directory,
                timeout=_INSTALL_TIMEOUT_SECONDS,
                cancel_event=cancel_event,
            )
        except BaseException:
            shutil.rmtree(target, ignore_errors=True)
            raise


def prepare_environment(
    requirements: list[str], *, target: Path, cancel_event: threading.Event | None = None
) -> str:
    """Install wheels directly; build source packages in the isolated runner."""
    import sys

    try:
        lock = resolve_requirements(requirements, python=sys.executable, cancel_event=cancel_event)
        install_locked_requirements(
            lock, python=sys.executable, target=target, cancel_event=cancel_event
        )
        return lock
    except PackageResolutionError as wheel_error:
        from backend.core.sandbox.package_builder import build_requirements

        try:
            return build_requirements(requirements, target=target, cancel_event=cancel_event)
        except PackageResolutionError as build_error:
            raise PackageResolutionError(
                f"Wheel installation failed: {wheel_error}\nSource build failed: {build_error}"
            ) from build_error
