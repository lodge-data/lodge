"""Validate and serve immutable files produced by an external task runner."""

from __future__ import annotations

import hashlib
import re
from http import HTTPStatus
from pathlib import Path
from typing import Any

MAX_OUTPUT_ARTIFACTS = 16
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")


class TaskOutputArtifactStore:
    def __init__(self, *, state_dir: Path, max_task_bytes: int):
        if max_task_bytes <= 0:
            raise ValueError("max_task_bytes must be positive")
        self.state_dir = state_dir
        self.max_task_bytes = max_task_bytes

    def validate_result(self, *, task_id: str, result: dict[str, Any]) -> list[dict[str, Any]]:
        raw = result.get("output_artifacts", [])
        if not isinstance(raw, list) or len(raw) > MAX_OUTPUT_ARTIFACTS:
            raise ValueError("output_artifacts must be a bounded array")
        task_dir = self.state_dir / task_id
        output_dir = task_dir / "outputs"
        if raw and (output_dir.is_symlink() or not output_dir.is_dir()):
            raise ValueError("task output directory is invalid")
        parsed: list[dict[str, Any]] = []
        names: set[str] = set()
        total = 0
        for item in raw:
            if not isinstance(item, dict) or set(item) != {
                "name",
                "path",
                "filename",
                "content_type",
                "size_bytes",
                "sha256",
            }:
                raise ValueError("output artifact declaration has an invalid shape")
            name = item["name"]
            filename = item["filename"]
            size = item["size_bytes"]
            content_type = item["content_type"]
            if not isinstance(name, str) or not _NAME.fullmatch(name) or name in names:
                raise ValueError("output artifact name is invalid")
            if item["path"] != f"outputs/{name}":
                raise ValueError("output artifact path is invalid")
            if (
                not isinstance(filename, str)
                or not filename
                or len(filename) > 512
                or Path(filename).name != filename
            ):
                raise ValueError("output artifact filename is invalid")
            if not _valid_content_type(content_type):
                raise ValueError("output artifact content type is invalid")
            if not isinstance(size, int) or isinstance(size, bool) or size <= 0:
                raise ValueError("output artifact size is invalid")
            if not isinstance(item["sha256"], str) or not _SHA256.fullmatch(item["sha256"]):
                raise ValueError("output artifact SHA-256 is invalid")
            total += size
            if total > self.max_task_bytes:
                raise ValueError("output artifacts exceed the configured task limit")
            path = task_dir / item["path"]
            if path.is_symlink() or not path.resolve().is_relative_to(task_dir.resolve()):
                raise ValueError("output artifact path escapes its task directory")
            if not _file_matches(path, size=size, sha256=item["sha256"]):
                raise ValueError("output artifact bytes do not match their declaration")
            names.add(name)
            parsed.append(dict(item))
        return parsed

    def open(self, *, task_id: str, result: dict[str, Any], name: str):
        declarations = self.validate_result(task_id=task_id, result=result)
        declaration = next((item for item in declarations if item["name"] == name), None)
        if declaration is None:
            raise KeyError(name)
        return (self.state_dir / task_id / declaration["path"]).open("rb"), declaration

    def open_completed(self, task: Any, *, name: str):
        if task.status != "succeeded" or (task.process is not None and task.process.poll() is None):
            raise ValueError("task outputs are unavailable before successful completion")
        return self.open(task_id=task.task_id, result=task.result, name=name)


def _valid_content_type(value: object) -> bool:
    if not isinstance(value, str) or not value or len(value) > 256 or not value.isascii():
        return False
    media_type = value.partition(";")[0].strip()
    return (
        media_type.count("/") == 1
        and all(part.strip() for part in media_type.split("/"))
        and not any(ord(character) < 32 or ord(character) == 127 for character in value)
    )


def _file_matches(path: Path, *, size: int, sha256: str) -> bool:
    if not path.is_file() or path.stat().st_size != size:
        return False
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest() == sha256


def stream_output_response(handler: Any, store: Any, *, task_id: str, name: str) -> None:
    try:
        source, metadata = store.output_artifacts.open_completed(store.get(task_id), name=name)
        handler.send_response(HTTPStatus.OK)
        handler.send_header("Content-Type", metadata["content_type"])
        handler.send_header("Content-Length", str(metadata["size_bytes"]))
        handler.send_header("X-Lodge-Content-SHA256", metadata["sha256"])
        handler.end_headers()
        with source:
            while chunk := source.read(1024 * 1024):
                handler.wfile.write(chunk)
    except KeyError:
        handler._json(HTTPStatus.NOT_FOUND, {"error": "output artifact not found"})
    except ValueError as exc:
        handler._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": str(exc)})


__all__ = ["TaskOutputArtifactStore", "stream_output_response"]
