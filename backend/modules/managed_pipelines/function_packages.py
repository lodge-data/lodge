"""Persist and stage a reproducible environment for a function's dependencies."""

from __future__ import annotations

import hashlib
import json
import platform
import sys
import sysconfig
import tarfile
import tempfile
import threading
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import IO, Any, cast

from sqlalchemy import text
from sqlmodel import Session

from backend.core.agent.workflow_automation.function_source_policy import (
    is_default_approved_package,
)
from backend.core.sandbox.package_inventory import import_roots, inventory
from backend.core.sandbox.package_resolver import PackageResolutionError, prepare_environment
from backend.core.sandbox.process_control import SandboxExecutionCancelled
from backend.models.automation import Function
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError
from backend.modules.object_storage import (
    ObjectNotFoundError,
    get_object_storage,
    project_storage_scope,
)


def needs_environment(requirements: list[str]) -> bool:
    return any(not is_default_approved_package(item) for item in requirements)


def _identity(requirements: list[str]) -> str:
    runtime = {
        "requirements": requirements,
        "python": sys.implementation.cache_tag,
        "platform": sysconfig.get_platform(),
        "libc": platform.libc_ver(),
    }
    encoded = json.dumps(runtime, separators=(",", ":"), ensure_ascii=False).encode()
    return hashlib.sha256(encoded).hexdigest()


def _check_cancel(cancel_event: threading.Event | None) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise SandboxExecutionCancelled("package preparation cancelled")


class _CancelableStream:
    def __init__(self, handle, cancel_event: threading.Event | None) -> None:
        self.handle = handle
        self.cancel_event = cancel_event

    def read(self, *args):
        _check_cancel(self.cancel_event)
        return self.handle.read(*args)

    def write(self, *args):
        _check_cancel(self.cancel_event)
        return self.handle.write(*args)

    def readinto(self, *args):
        _check_cancel(self.cancel_event)
        return self.handle.readinto(*args)

    def __getattr__(self, name):
        return getattr(self.handle, name)


def _digest(path: Path, cancel_event: threading.Event | None) -> str:
    checksum = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            _check_cancel(cancel_event)
            checksum.update(chunk)
    return checksum.hexdigest()


def stage_function_environment(
    session: Session,
    project: Project,
    function: Function,
    destination: Path,
    *,
    cancel_event: threading.Event | None = None,
) -> dict[str, Any] | None:
    requirements = list(function.package_requirements or [])
    if not needs_environment(requirements):
        return None
    identity = _identity(requirements)
    prefix = f"function-packages/{function.id}/{identity}"
    manifest_key = f"{prefix}/manifest.json"
    with project_storage_scope(project.tenant_id, project.id):
        storage = get_object_storage()
        # A transaction lock serializes first publication across workers, while
        # each object is scoped to this exact function and dependency set.
        if session.get_bind().dialect.name == "postgresql":
            key = {"key": f"function-packages:{project.id}:{function.id}:{identity}"}
            while not session.execute(
                text("SELECT pg_try_advisory_xact_lock(hashtextextended(:key, 0))"), key
            ).scalar_one():
                _check_cancel(cancel_event)
                if cancel_event is None:
                    threading.Event().wait(0.2)
                elif cancel_event.wait(0.2):
                    _check_cancel(cancel_event)
        try:
            metadata = json.loads(storage.get(manifest_key))
        except ObjectNotFoundError:
            metadata = _create_environment(storage, prefix, requirements, cancel_event=cancel_event)
            # A failed write may still complete after a subsequent read. Keep
            # the archive so a late manifest cannot reference a deleted blob.
            storage.put(
                manifest_key,
                json.dumps(metadata, separators=(",", ":")).encode(),
                content_type="application/json",
            )
        if not isinstance(metadata, dict) or metadata.get("requirements") != requirements:
            raise ValueError(
                "function package environment metadata does not match its requirements"
            )
        archive_key = metadata.get("archive_key")
        if not isinstance(archive_key, str) or not archive_key.startswith(prefix + "/"):
            raise ValueError("invalid function package environment location")
        with tempfile.TemporaryFile() as archive_file:
            storage.download_to(
                archive_key, cast(IO[bytes], _CancelableStream(archive_file, cancel_event))
            )
            archive_file.seek(0)
            checksum = hashlib.sha256()
            while chunk := archive_file.read(1024 * 1024):
                _check_cancel(cancel_event)
                checksum.update(chunk)
            digest = checksum.hexdigest()
            if digest != metadata.get("sha256"):
                raise ValueError("function package environment failed its integrity check")
            archive_file.seek(0)
            destination.mkdir(parents=True, exist_ok=False)
            with tarfile.open(
                fileobj=_CancelableStream(archive_file, cancel_event), mode="r:gz"
            ) as archive:
                for member in archive:
                    _check_cancel(cancel_event)
                    if not (member.isfile() or member.isdir()):
                        raise ValueError("function package archive contains an unsafe entry")
                    archive.extract(member, destination, filter="data")
        packages = destination / "site-packages"
        if inventory(packages, cancel_check=lambda: _check_cancel(cancel_event)) != metadata.get(
            "inventory"
        ):
            raise ValueError("function package environment contents do not match their manifest")
        if import_roots(packages) != metadata.get("import_roots"):
            raise ValueError("function package imports do not match their manifest")
        metadata["manifest_key"] = manifest_key
        return metadata


@contextmanager
def function_environment(
    session: Session,
    project: Project,
    function: Function,
    *,
    cancel_event: threading.Event | None = None,
):
    if not needs_environment(list(function.package_requirements or [])):
        yield None, None
        return
    with tempfile.TemporaryDirectory(prefix="lodge-function-environment-") as temp:
        destination = Path(temp) / "environment"
        try:
            metadata = stage_function_environment(
                session, project, function, destination, cancel_event=cancel_event
            )
        except SandboxExecutionCancelled as exc:
            raise ManagedPipelineValidationError("package preparation cancelled") from exc
        except (PackageResolutionError, OSError, ValueError) as exc:
            raise ManagedPipelineValidationError(
                f"unable to prepare function packages: {exc}"
            ) from exc
        yield destination / "site-packages", metadata


def _create_environment(
    storage, prefix: str, requirements: list[str], *, cancel_event: threading.Event | None
) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="lodge-function-packages-") as temp:
        root = Path(temp)
        packages = root / "site-packages"
        lock = prepare_environment(requirements, target=packages, cancel_event=cancel_event)
        _check_cancel(cancel_event)
        contents = inventory(packages, cancel_check=lambda: _check_cancel(cancel_event))
        roots = import_roots(packages)
        archive = root / "environment.tar.gz"
        with tarfile.open(archive, "w:gz") as handle:

            def check_cancel(member):
                _check_cancel(cancel_event)
                return member

            handle.add(packages, arcname="site-packages", filter=check_cancel)
        digest = _digest(archive, cancel_event)
        key = f"{prefix}/{uuid.uuid4().hex}.tar.gz"
        _check_cancel(cancel_event)
        with archive.open("rb") as archive_handle:
            storage.put(
                key,
                _CancelableStream(archive_handle, cancel_event),
                content_type="application/gzip",
            )
        return {
            "requirements": requirements,
            "lock": lock,
            "archive_key": key,
            "sha256": digest,
            "import_roots": roots,
            "inventory": contents,
        }


@contextmanager
def watch_package_cancellation(run_id: uuid.UUID | None):
    if run_id is None:
        yield None
        return
    from backend.core.jobs.cancel_flag import is_run_cancel_requested

    stopped = threading.Event()
    cancelled = threading.Event()

    def watch() -> None:
        while not stopped.wait(0.25):
            if is_run_cancel_requested(run_id):
                cancelled.set()
                return

    if is_run_cancel_requested(run_id):
        cancelled.set()
    thread = threading.Thread(target=watch, daemon=True)
    thread.start()
    try:
        yield cancelled
    finally:
        stopped.set()
        thread.join(timeout=1)
