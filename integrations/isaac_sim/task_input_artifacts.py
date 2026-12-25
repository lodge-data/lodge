"""Bounded, hash-verified input staging for the external task bridge."""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import uuid
from pathlib import Path
from typing import Any, BinaryIO

MAX_INPUT_ARTIFACTS = 18
_ARTIFACT_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_SOURCE_KIND = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")


class InputArtifactConflict(ValueError):
    """A retry attempted to change an already staged task input."""


class TaskInputArtifactStore:
    def __init__(self, *, state_dir: Path, max_task_bytes: int):
        if max_task_bytes <= 0:
            raise ValueError("max_task_bytes must be positive")
        self.state_dir = state_dir
        self.max_task_bytes = max_task_bytes
        self._lock = threading.RLock()

    def stage(
        self,
        *,
        task_id: str,
        name: str,
        source: BinaryIO,
        size_bytes: int,
        sha256: str,
        content_type: str,
    ) -> dict[str, Any]:
        _validate_task_id(task_id)
        _validate_name(name)
        if size_bytes <= 0 or size_bytes > self.max_task_bytes:
            raise ValueError("input artifact size is outside the configured task limit")
        if not _SHA256.fullmatch(sha256):
            raise ValueError("input artifact SHA-256 is invalid")
        if (
            not content_type
            or len(content_type) > 256
            or any(character in content_type for character in "\r\n\x00")
        ):
            raise ValueError("input artifact content type is invalid")

        with self._lock:
            task_dir = self.state_dir / task_id
            input_dir = task_dir / "inputs"
            input_dir.mkdir(parents=True, mode=0o700, exist_ok=True)
            manifest = self._read_manifest(task_dir)
            metadata = {
                "name": name,
                "path": f"inputs/{name}",
                "content_type": content_type,
                "size_bytes": size_bytes,
                "sha256": sha256,
            }
            existing = manifest.get(name)
            destination = input_dir / name
            if existing is not None:
                if existing != metadata or not _file_matches(destination, metadata):
                    raise InputArtifactConflict("task input name was reused with different content")
                return metadata
            if (task_dir / "request.json").exists():
                raise InputArtifactConflict("task inputs cannot change after submission")
            if len(manifest) >= MAX_INPUT_ARTIFACTS:
                raise ValueError(f"a task supports at most {MAX_INPUT_ARTIFACTS} input artifacts")
            if sum(int(item["size_bytes"]) for item in manifest.values()) + size_bytes > (
                self.max_task_bytes
            ):
                raise ValueError("task input artifacts exceed the configured total size limit")

            temporary = input_dir / f".{name}.{uuid.uuid4().hex}.upload"
            digest = hashlib.sha256()
            remaining = size_bytes
            try:
                with temporary.open("xb") as output:
                    while remaining:
                        chunk = source.read(min(1024 * 1024, remaining))
                        if not chunk:
                            raise ValueError("input artifact body ended before Content-Length")
                        output.write(chunk)
                        digest.update(chunk)
                        remaining -= len(chunk)
                    output.flush()
                    os.fsync(output.fileno())
                if digest.hexdigest() != sha256:
                    raise ValueError("input artifact hash does not match its declaration")
                temporary.replace(destination)
                manifest[name] = metadata
                self._write_manifest(task_dir, manifest)
            except Exception:
                temporary.unlink(missing_ok=True)
                raise
            return metadata

    def validate_request(
        self,
        *,
        task_id: str,
        declared: object,
    ) -> None:
        _validate_task_id(task_id)
        if declared is None:
            declared = []
        if not isinstance(declared, list) or len(declared) > MAX_INPUT_ARTIFACTS:
            raise ValueError("input_artifacts must be a bounded array")
        task_dir = self.state_dir / task_id
        with self._lock:
            staged = self._read_manifest(task_dir)
            names: set[str] = set()
            for item in declared:
                if not isinstance(item, dict):
                    raise ValueError("input artifact declarations must be objects")
                name = item.get("name")
                _validate_name(name)
                if name in names:
                    raise ValueError("input artifact declarations must have unique names")
                names.add(name)
                if item.get("path") != f"inputs/{name}":
                    raise ValueError("input artifact path must match its staged relative path")
                source_kind = item.get("source_kind")
                if source_kind is None:
                    try:
                        uuid.UUID(str(item.get("file_id")))
                    except (TypeError, ValueError) as exc:
                        raise ValueError("input artifact file_id must be a UUID") from exc
                else:
                    if not isinstance(source_kind, str) or not _SOURCE_KIND.fullmatch(source_kind):
                        raise ValueError("input artifact source_kind is invalid")
                    try:
                        uuid.UUID(str(item.get("source_id")))
                    except (TypeError, ValueError) as exc:
                        raise ValueError("input artifact source_id must be a UUID") from exc
                filename = item.get("filename")
                if (
                    not isinstance(filename, str)
                    or not filename
                    or len(filename) > 512
                    or Path(filename).name != filename
                ):
                    raise ValueError("input artifact filename is invalid")
                expected = staged.get(name)
                comparable = {
                    key: item.get(key)
                    for key in ("name", "path", "content_type", "size_bytes", "sha256")
                }
                if expected is None or comparable != expected:
                    raise ValueError("input artifact declaration does not match staged bytes")
                if not _file_matches(task_dir / expected["path"], expected):
                    raise ValueError("staged input artifact bytes failed verification")
            if names != set(staged):
                raise ValueError("submitted task must declare every staged input artifact")

    @staticmethod
    def _read_manifest(task_dir: Path) -> dict[str, dict[str, Any]]:
        path = task_dir / "inputs" / "manifest.json"
        if not path.exists():
            return {}
        payload = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("task input manifest is invalid")
        return {str(name): dict(item) for name, item in payload.items()}

    @staticmethod
    def _write_manifest(task_dir: Path, manifest: dict[str, dict[str, Any]]) -> None:
        path = task_dir / "inputs" / "manifest.json"
        temporary = path.with_suffix(".json.tmp")
        temporary.write_text(
            json.dumps(manifest, separators=(",", ":"), sort_keys=True),
            encoding="utf-8",
        )
        temporary.replace(path)


def verified_input_path(
    request_path: Path,
    request: dict[str, Any],
    *,
    name: str,
    content_types: frozenset[str],
) -> Path:
    """Resolve one declared task input and re-verify it at runner read time."""

    matches = [
        item
        for item in request.get("input_artifacts") or []
        if isinstance(item, dict) and item.get("name") == name
    ]
    if len(matches) != 1:
        raise ValueError(f"external task must declare exactly one {name}")
    declaration = matches[0]
    if declaration.get("path") != f"inputs/{name}":
        raise ValueError("input artifact path must match its staged relative path")
    if declaration.get("content_type") not in content_types:
        raise ValueError(f"external task input {name} has an unsupported content type")
    task_root = request_path.resolve().parent
    path = task_root / "inputs" / name
    if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(task_root):
        raise ValueError(f"external task input is unavailable: inputs/{name}")
    if not _file_matches(path, declaration):
        raise ValueError(f"external task input {name} failed verification")
    return path


def _validate_task_id(task_id: object) -> None:
    try:
        parsed = uuid.UUID(str(task_id))
    except (TypeError, ValueError) as exc:
        raise ValueError("task input task_id must be a UUID") from exc
    if str(parsed) != str(task_id):
        raise ValueError("task input task_id must use canonical UUID form")


def _validate_name(name: object) -> None:
    if not isinstance(name, str) or not _ARTIFACT_NAME.fullmatch(name):
        raise ValueError("input artifact name is invalid")


def _file_matches(path: Path, expected: dict[str, Any]) -> bool:
    if not path.is_file() or path.stat().st_size != expected.get("size_bytes"):
        return False
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest() == expected.get("sha256")


__all__ = ["InputArtifactConflict", "TaskInputArtifactStore", "verified_input_path"]
