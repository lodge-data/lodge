"""Materialize and scan the bounded filesystem used by app IDE sessions."""

from __future__ import annotations

import json
import os
import shutil
import stat
import unicodedata
import uuid
from collections.abc import Callable
from pathlib import Path

from backend.models.workspaces.app import AppWorkspace
from backend.models.workspaces.app_contracts import (
    MAX_SOURCE_BYTES,
    MAX_SOURCE_DIRECTORIES,
    MAX_SOURCE_FILE_BYTES,
    MAX_SOURCE_FILES,
    validate_dependencies,
    validate_source_directories,
    validate_source_files,
    validate_source_path,
)
from backend.modules.app_workspaces.ide_control import (
    READY_SCHEMA,
    SAVE_ACK_SCHEMA,
    SAVE_REQUEST_SCHEMA,
    AppIdeFilesystemError,
    AppIdeFlushTimeout,
    request_editor_flush,
    runtime_is_ready,
)
from backend.modules.app_workspaces.ide_editor_support import (
    SCAFFOLD_PATHS,
    TSCONFIG_PATH,
    editor_scaffold,
    is_editor_scaffold,
)


def session_directory(shared_root: str, session_id: uuid.UUID) -> Path:
    root = Path(shared_root).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = root / str(session_id)
    if path.parent != root:
        raise AppIdeFilesystemError("invalid IDE session directory")
    return path


def materialize_workspace(
    workspace: AppWorkspace,
    *,
    shared_root: str,
    session_id: uuid.UUID,
) -> Path:
    """Write the complete saved text tree into a fresh session directory."""

    source_files = dict(workspace.source_files)
    dependencies = validate_dependencies(dict(workspace.dependencies))
    source_files["package.json"] = canonical_package_json(
        source_files.get("package.json"), dependencies
    )
    directories = validate_source_directories(list(workspace.source_directories), source_files)
    files = validate_source_files(source_files)
    bundled_react_types = TSCONFIG_PATH not in files and TSCONFIG_PATH not in directories
    for relative, content in editor_scaffold(
        dependencies, bundled_react_types=bundled_react_types
    ).items():
        if relative not in files and relative not in directories:
            files[relative] = content
    return materialize_source_files(
        files,
        directories=directories,
        shared_root=shared_root,
        session_id=session_id,
    )


def materialize_source_files(
    files: dict[str, str],
    *,
    shared_root: str,
    session_id: uuid.UUID,
    directories: list[str] | None = None,
) -> Path:
    """Atomically publish a validated text tree for the shared browser editor."""

    # Validate paths again at the write boundary, including generated files.
    directories = validate_source_directories(directories or [], files)
    for relative in files:
        validate_source_path(relative)
    session_path = session_directory(shared_root, session_id)
    workspace_path = session_path / "workspace"
    if session_path.exists():
        raise AppIdeFilesystemError("IDE session directory already exists")
    staging = session_path.with_name(f".{session_path.name}.staging-{uuid.uuid4().hex}")
    try:
        staging_workspace = staging / "workspace"
        staging_workspace.mkdir(parents=True, mode=0o700)
        for directory in sorted(directories, key=lambda value: (value.count("/"), value)):
            (staging_workspace / directory).mkdir(parents=True, exist_ok=True, mode=0o700)
        for relative, content in sorted(files.items()):
            destination = staging_workspace / relative
            destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            destination.write_text(content, encoding="utf-8", newline="")
            destination.chmod(0o600)
        staging.rename(session_path)
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return workspace_path


def scan_workspace(
    workspace_path: Path,
    *,
    validate_files: Callable[[dict[str, str]], dict[str, str]] = validate_source_files,
    max_total_bytes: int = MAX_SOURCE_BYTES,
    strip_scaffold: bool = True,
) -> tuple[dict[str, str], list[str]]:
    """Read a stable tree through directory descriptors, never path prefixes."""

    directory_flags = os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_NOFOLLOW", 0)
    try:
        root_descriptor = os.open(workspace_path, directory_flags)
    except OSError as exc:
        raise AppIdeFilesystemError("IDE workspace directory is unavailable") from exc
    source_files: dict[str, str] = {}
    source_directories: list[str] = []
    collision_keys: dict[str, str] = {}
    total_bytes = [0]
    snapshot_descriptors: list[tuple[int, tuple[int, ...], str]] = []
    try:
        root_stat = os.fstat(root_descriptor)
        if not stat.S_ISDIR(root_stat.st_mode):
            raise AppIdeFilesystemError("IDE workspace root must be a regular directory")
        snapshot_descriptors.append((os.dup(root_descriptor), _stat_signature(root_stat), "."))
        _scan_directory(
            root_descriptor,
            prefix="",
            source_files=source_files,
            source_directories=source_directories,
            collision_keys=collision_keys,
            total_bytes=total_bytes,
            root_device=root_stat.st_dev,
            max_total_bytes=max_total_bytes,
            snapshot_descriptors=snapshot_descriptors,
        )
        _verify_snapshot(snapshot_descriptors)
    finally:
        for descriptor, _signature, _relative in snapshot_descriptors:
            os.close(descriptor)
        os.close(root_descriptor)
    for relative in SCAFFOLD_PATHS if strip_scaffold else ():
        if is_editor_scaffold(relative, source_files.get(relative, "")):
            del source_files[relative]
    try:
        validated_files = validate_files(source_files)
        validated_directories = validate_source_directories(
            source_directories,
            validated_files,
        )
    except ValueError as exc:
        raise AppIdeFilesystemError(str(exc)) from exc
    return validated_files, validated_directories


def canonical_package_json(existing: str | None, dependencies: dict[str, str]) -> str:
    """Preserve package metadata while enforcing Lodge's executable dependency contract."""

    payload: object = {}
    if existing is not None:
        try:
            payload = json.loads(existing)
        except json.JSONDecodeError as exc:
            raise AppIdeFilesystemError("package.json must contain valid JSON") from exc
    if not isinstance(payload, dict):
        raise AppIdeFilesystemError("package.json must contain a JSON object")
    try:
        validated_dependencies = validate_dependencies(dependencies)
    except ValueError as exc:
        raise AppIdeFilesystemError(str(exc)) from exc
    payload["private"] = True
    payload["type"] = "module"
    payload["dependencies"] = validated_dependencies
    return json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True) + "\n"


def dependencies_from_package_json(source_files: dict[str, str]) -> dict[str, str]:
    package_source = source_files.get("package.json")
    if package_source is None:
        raise AppIdeFilesystemError("package.json is required")
    try:
        payload = json.loads(package_source)
    except json.JSONDecodeError as exc:
        raise AppIdeFilesystemError("package.json must contain valid JSON") from exc
    if not isinstance(payload, dict):
        raise AppIdeFilesystemError("package.json must contain a JSON object")
    dependencies = payload.get("dependencies")
    if not isinstance(dependencies, dict):
        raise AppIdeFilesystemError("package.json dependencies must be an object")
    try:
        validated = validate_dependencies(dependencies)
    except ValueError as exc:
        raise AppIdeFilesystemError(str(exc)) from exc
    source_files["package.json"] = canonical_package_json(package_source, validated)
    return validated


def _scan_directory(
    descriptor: int,
    *,
    prefix: str,
    source_files: dict[str, str],
    source_directories: list[str],
    collision_keys: dict[str, str],
    total_bytes: list[int],
    root_device: int,
    max_total_bytes: int,
    snapshot_descriptors: list[tuple[int, tuple[int, ...], str]],
) -> None:
    before = os.fstat(descriptor)
    names = sorted(os.listdir(descriptor))
    for name in names:
        relative = f"{prefix}/{name}" if prefix else name
        _record_collision_key(relative, collision_keys)
        try:
            metadata = os.stat(name, dir_fd=descriptor, follow_symlinks=False)
        except OSError as exc:
            raise AppIdeFilesystemError(
                f"unable to inspect IDE workspace path: {relative!r}"
            ) from exc
        if metadata.st_dev != root_device:
            raise AppIdeFilesystemError(
                f"IDE workspace path crosses a filesystem boundary: {relative!r}"
            )
        if stat.S_ISDIR(metadata.st_mode):
            child_flags = os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_NOFOLLOW", 0)
            try:
                child = os.open(name, child_flags, dir_fd=descriptor)
            except OSError as exc:
                raise AppIdeFilesystemError(
                    f"IDE workspace path is not a stable directory: {relative!r}"
                ) from exc
            try:
                opened = os.fstat(child)
                if (metadata.st_dev, metadata.st_ino) != (opened.st_dev, opened.st_ino):
                    raise AppIdeFilesystemError(
                        f"IDE workspace directory changed while it was being saved: {relative!r}"
                    )
                snapshot_descriptors.append((os.dup(child), _stat_signature(opened), relative))
                source_directories.append(relative)
                if len(source_directories) > MAX_SOURCE_DIRECTORIES:
                    raise AppIdeFilesystemError(
                        f"source_directories exceeds the {MAX_SOURCE_DIRECTORIES}-directory limit"
                    )
                _scan_directory(
                    child,
                    prefix=relative,
                    source_files=source_files,
                    source_directories=source_directories,
                    collision_keys=collision_keys,
                    total_bytes=total_bytes,
                    root_device=root_device,
                    max_total_bytes=max_total_bytes,
                    snapshot_descriptors=snapshot_descriptors,
                )
            finally:
                os.close(child)
        elif stat.S_ISREG(metadata.st_mode):
            content, size = _read_regular_file(
                descriptor,
                name,
                relative,
                metadata,
                root_device=root_device,
                snapshot_descriptors=snapshot_descriptors,
            )
            total_bytes[0] += size
            if total_bytes[0] > max_total_bytes:
                raise AppIdeFilesystemError(
                    f"source_files exceeds the {max_total_bytes}-byte total limit"
                )
            source_files[relative] = content
            if len(source_files) > MAX_SOURCE_FILES:
                raise AppIdeFilesystemError(
                    f"source_files exceeds the {MAX_SOURCE_FILES}-file limit"
                )
        else:
            raise AppIdeFilesystemError(
                f"IDE workspace path is not a regular file or directory: {relative!r}"
            )
    after = os.fstat(descriptor)
    if (
        before.st_dev,
        before.st_ino,
        before.st_mtime_ns,
        names,
    ) != (
        after.st_dev,
        after.st_ino,
        after.st_mtime_ns,
        sorted(os.listdir(descriptor)),
    ):
        label = prefix or "."
        raise AppIdeFilesystemError(
            f"IDE workspace directory changed while it was being saved: {label!r}"
        )


def _read_regular_file(
    directory_descriptor: int,
    name: str,
    relative: str,
    expected: os.stat_result,
    *,
    root_device: int,
    snapshot_descriptors: list[tuple[int, tuple[int, ...], str]],
) -> tuple[str, int]:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(name, flags, dir_fd=directory_descriptor)
    except OSError as exc:
        raise AppIdeFilesystemError(f"unable to read IDE workspace file: {relative!r}") from exc
    try:
        before = os.fstat(descriptor)
        if not stat.S_ISREG(before.st_mode):
            raise AppIdeFilesystemError(f"IDE workspace path is not a regular file: {relative!r}")
        if before.st_dev != root_device:
            raise AppIdeFilesystemError(
                f"IDE workspace path crosses a filesystem boundary: {relative!r}"
            )
        if before.st_nlink != 1:
            raise AppIdeFilesystemError(f"IDE workspace file must not be a hardlink: {relative!r}")
        if (expected.st_dev, expected.st_ino) != (before.st_dev, before.st_ino):
            raise AppIdeFilesystemError(
                f"IDE workspace file changed while it was being saved: {relative!r}"
            )
        if before.st_size > MAX_SOURCE_FILE_BYTES:
            raise AppIdeFilesystemError(
                f"source file {relative!r} exceeds the {MAX_SOURCE_FILE_BYTES}-byte limit"
            )
        payload = bytearray()
        while chunk := os.read(descriptor, min(64 * 1024, MAX_SOURCE_FILE_BYTES + 1)):
            payload.extend(chunk)
            if len(payload) > MAX_SOURCE_FILE_BYTES:
                raise AppIdeFilesystemError(
                    f"source file {relative!r} exceeds the {MAX_SOURCE_FILE_BYTES}-byte limit"
                )
        after = os.fstat(descriptor)
        if (before.st_ino, before.st_size, before.st_mtime_ns) != (
            after.st_ino,
            after.st_size,
            after.st_mtime_ns,
        ):
            raise AppIdeFilesystemError(
                f"IDE workspace file changed while it was being saved: {relative!r}"
            )
        snapshot_descriptors.append((os.dup(descriptor), _stat_signature(after), relative))
    finally:
        os.close(descriptor)
    try:
        return bytes(payload).decode("utf-8"), len(payload)
    except UnicodeDecodeError as exc:
        raise AppIdeFilesystemError(f"source file {relative!r} must contain UTF-8 text") from exc


def _stat_signature(metadata: os.stat_result) -> tuple[int, ...]:
    return (
        metadata.st_dev,
        metadata.st_ino,
        metadata.st_mode,
        metadata.st_nlink,
        metadata.st_size,
        metadata.st_mtime_ns,
        metadata.st_ctime_ns,
    )


def _verify_snapshot(
    descriptors: list[tuple[int, tuple[int, ...], str]],
) -> None:
    for descriptor, expected, relative in descriptors:
        if _stat_signature(os.fstat(descriptor)) != expected:
            raise AppIdeFilesystemError(
                f"IDE workspace changed while it was being saved: {relative!r}"
            )


def _record_collision_key(relative: str, seen: dict[str, str]) -> None:
    collision_key = unicodedata.normalize("NFC", relative).casefold()
    previous = seen.get(collision_key)
    if previous is not None and previous != relative:
        raise AppIdeFilesystemError(
            f"IDE workspace paths collide across case or Unicode normalization: "
            f"{previous!r} and {relative!r}"
        )
    seen[collision_key] = relative


__all__ = [
    "AppIdeFilesystemError",
    "AppIdeFlushTimeout",
    "READY_SCHEMA",
    "SAVE_ACK_SCHEMA",
    "SAVE_REQUEST_SCHEMA",
    "canonical_package_json",
    "dependencies_from_package_json",
    "materialize_workspace",
    "materialize_source_files",
    "request_editor_flush",
    "runtime_is_ready",
    "scan_workspace",
    "session_directory",
]
