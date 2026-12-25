"""Conversation-scoped Python package environments."""

from __future__ import annotations

import asyncio
import contextlib
import fcntl
import hashlib
import json
import logging
import os
import re
import shutil
import tempfile
import threading
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Callable, Iterator

from packaging.utils import canonicalize_name

from backend.core.agent.permissions import ToolPreview
from backend.core.agent.provenance import provenance_marker, record_agent_action
from backend.core.agent.run_python.session_storage import session_root
from backend.core.sandbox.package_inventory import import_roots
from backend.core.sandbox.package_requirements import parse_requirements
from backend.core.sandbox.package_resolver import prepare_environment
from backend.core.sandbox.process_control import SandboxExecutionCancelled
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind

logger = logging.getLogger(__name__)


def package_install_preview(tool_input: dict) -> ToolPreview:
    requirements = tool_input.get("requirements")
    label = ", ".join(str(item) for item in requirements) if isinstance(requirements, list) else ""
    digest = hashlib.sha256(json.dumps(requirements, ensure_ascii=False).encode()).hexdigest()
    return ToolPreview(
        summary=f"Install Python packages: {label or '(none specified)'}",
        subject=f"python-packages:{digest}",
        details=[("packages", label or "(none specified)")],
    )


async def execute_package_install(execute, tool_input: dict) -> dict:
    cancel_event = threading.Event()
    task = asyncio.create_task(asyncio.to_thread(execute, tool_input, cancel_event))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        cancel_event.set()
        with contextlib.suppress(Exception):
            await asyncio.shield(task)
        raise


def _root(conversation_id: uuid.UUID) -> Path:
    root = session_root() / f"{conversation_id}.packages"
    if root.is_symlink():
        raise ValueError("invalid session package directory")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    return root


@contextmanager
def _locked(root: Path, cancel_event: threading.Event | None = None) -> Iterator[None]:
    with (root / ".lock").open("a+") as handle:
        if cancel_event is None:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        else:
            while True:
                if cancel_event.is_set():
                    raise SandboxExecutionCancelled("package installation cancelled")
                try:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    cancel_event.wait(0.1)
        try:
            root.touch()
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _manifest(root: Path) -> dict:
    path = root / "manifest.json"
    if not path.exists():
        return {}
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError("invalid session package manifest")
    return value


def install_session_packages(
    conversation_id: uuid.UUID,
    requirements: list[str],
    *,
    cancel_event: threading.Event | None = None,
    before_publish: Callable[[dict], None] | None = None,
) -> dict:
    requested = parse_requirements(requirements)
    if not requested:
        raise ValueError("at least one package requirement is required")
    root = _root(conversation_id)
    with _locked(root, cancel_event):
        previous = _manifest(root)
        old_environment = previous.get("environment")
        if old_environment is not None and (
            not isinstance(old_environment, str)
            or not re.fullmatch(r"env-[0-9a-f]{32}", old_environment)
        ):
            raise ValueError("invalid session package environment")
        combined = {
            canonicalize_name(item.name): str(item)
            for item in parse_requirements(previous.get("requirements", []))
        }
        combined.update({canonicalize_name(item.name): str(item) for item in requested})
        all_requirements = list(combined.values())
        with tempfile.TemporaryDirectory(prefix="building-", dir=root) as tmp:
            building = Path(tmp)
            packages = building / "site-packages"
            lock = prepare_environment(all_requirements, target=packages, cancel_event=cancel_event)
            if cancel_event is not None and cancel_event.is_set():
                raise SandboxExecutionCancelled("package installation cancelled")
            environment = f"env-{uuid.uuid4().hex}"
            roots = import_roots(packages)
            os.replace(packages, root / environment)
        manifest = {
            "requirements": all_requirements,
            "lock": lock,
            "environment": environment,
            "import_roots": roots,
        }
        if before_publish is not None:
            try:
                before_publish(manifest)
            except Exception:
                shutil.rmtree(root / environment)
                raise
        temp_manifest = root / f"manifest-{uuid.uuid4().hex}.tmp"
        temp_manifest.write_text(json.dumps(manifest), encoding="utf-8")
        os.replace(temp_manifest, root / "manifest.json")
        if old_environment:
            try:
                shutil.rmtree(root / old_environment)
            except OSError:
                logger.exception("could not remove replaced session package environment")
        return {"requirements": all_requirements, "lock": lock, "import_roots": roots}


def install_audited_packages(tool, requirements: list[str], cancel_event) -> dict:
    context = tool._invocation_context
    if context is None or context.conversation_id != tool._conversation_id:
        raise ValueError("package installation requires an authenticated conversation")

    def record(manifest: dict) -> None:
        with tool._session_factory() as session:
            project = session.get(Project, tool._project_id)
            if project is None:
                raise ValueError("package installation project is unavailable")
            recorded = record_agent_action(
                session,
                context=context,
                target_kind=AssetKind.CONVERSATION,
                target_id=tool._conversation_id,
                action="prepare_python_packages",
                tenant_id=project.tenant_id,
                user_id=tool._user_id,
                extra={
                    "requested": requirements,
                    "resolved": manifest["requirements"],
                    "lock": manifest["lock"],
                },
            )
            if not recorded:
                raise ValueError("package installation could not be audited")
            session.commit()

    result = install_session_packages(
        tool._conversation_id, requirements, cancel_event=cancel_event, before_publish=record
    )
    return provenance_marker(result, records=1)


def stage_session_packages(conversation_id: uuid.UUID, target: Path) -> list[str]:
    """Stage a fresh copy; sandbox mutations never alter the saved environment."""
    root_path = session_root() / f"{conversation_id}.packages"
    if not root_path.exists() and not root_path.is_symlink():
        return []
    root = _root(conversation_id)
    with _locked(root):
        manifest = _manifest(root)
        environment = manifest.get("environment")
        if not environment:
            return []
        if not isinstance(environment, str) or not re.fullmatch(r"env-[0-9a-f]{32}", environment):
            raise ValueError("invalid session package environment")
        source = root / environment
        for directory, subdirs, files in os.walk(source, followlinks=False):
            if any((Path(directory) / item).is_symlink() for item in (*subdirs, *files)):
                raise ValueError("package environments may not contain symbolic links")
        if target.is_symlink():
            target.unlink()
        elif target.exists():
            shutil.rmtree(target)
        shutil.copytree(source, target, symlinks=False)
        return list(manifest["import_roots"])


@contextmanager
def staged_session_packages(conversation_id: uuid.UUID, workdir: Path):
    """Provide one private staged copy for the lifetime of a single execution."""
    root_path = session_root() / f"{conversation_id}.packages"
    if not root_path.exists() and not root_path.is_symlink():
        yield None, []
        return
    runner_dir = workdir.parent / "runner"
    if runner_dir.is_symlink():
        raise ValueError("invalid session runner directory")
    runner_dir.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="packages-", dir=runner_dir) as temp:
        target = Path(temp) / "site-packages"
        roots = stage_session_packages(conversation_id, target)
        yield (target if target.exists() else None), roots
