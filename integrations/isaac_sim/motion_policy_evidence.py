"""Persist and package complete motion-policy inference evidence."""

from __future__ import annotations

import hashlib
import io
import json
import re
import tarfile
from pathlib import Path
from typing import Any

MAX_EVIDENCE_BYTES = 480 * 1024 * 1024
MAX_EVIDENCE_ARCHIVE_BYTES = MAX_EVIDENCE_BYTES + 16 * 1024 * 1024
MAX_EVIDENCE_MEMBERS = 100_000
MAX_EVIDENCE_MEMBER_BYTES = 8 * 1024 * 1024
_STEP_PATH = re.compile(r"^steps/(\d{6})/([^/]+)$")
_ARTIFACT_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


def canonical_json(value: object) -> bytes:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


class FileEvidenceSink:
    """Persist every learned-policy inference without previews or truncation."""

    def __init__(self, root: Path, *, maximum_bytes: int = MAX_EVIDENCE_BYTES) -> None:
        if maximum_bytes <= 0:
            raise ValueError("learned-motion evidence byte limit must be positive")
        self.root = root
        self.maximum_bytes = maximum_bytes
        self.size_bytes = 0
        self.records: list[dict[str, Any]] = []

    def record(
        self,
        evidence: dict[str, Any],
        *,
        action_json: bytes,
        model_input: bytes | None,
        model_output: bytes | None,
        recurrent_state: bytes | None,
    ) -> None:
        sequence = int(evidence["sequence"])
        artifacts = {
            "action.json": action_json,
            "model_input.bin": model_input,
            "model_output.bin": model_output,
            "recurrent_state.bin": recurrent_state,
        }
        manifest: dict[str, dict[str, Any]] = {}
        for name, content in artifacts.items():
            if content is None:
                continue
            manifest[name] = {"bytes": len(content), "sha256": sha256_bytes(content)}
        record = {**evidence, "artifacts": manifest}
        record_bytes = canonical_json(record) + b"\n"
        added_bytes = len(record_bytes) + sum(
            len(content) for content in artifacts.values() if content is not None
        )
        if self.size_bytes + added_bytes > self.maximum_bytes:
            raise ValueError("learned-motion evidence exceeds its byte limit")
        directory = self.root / "steps" / f"{sequence:06d}"
        directory.mkdir(parents=True, exist_ok=False)
        for name, content in artifacts.items():
            if content is not None:
                (directory / name).write_bytes(content)
        (directory / "evidence.json").write_bytes(record_bytes)
        self.size_bytes += added_bytes
        self.records.append(record)

    def manifest_sha256(self) -> str:
        return sha256_bytes(canonical_json(self.records))


def write_evidence_archive(source: Path, destination: Path) -> dict[str, Any]:
    """Write a deterministic tar archive and return bridge artifact metadata."""

    if source.is_symlink() or not source.is_dir():
        raise ValueError("learned-motion evidence directory is unavailable or unsafe")
    if destination.exists():
        raise ValueError("learned-motion evidence archive already exists")
    destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    files = sorted(path for path in source.rglob("*") if path.is_file())
    if not files:
        raise ValueError("learned-motion evidence archive cannot be empty")
    with tarfile.open(destination, mode="w", format=tarfile.PAX_FORMAT) as archive:
        for path in files:
            if path.is_symlink() or not path.resolve().is_relative_to(source.resolve()):
                raise ValueError("learned-motion evidence path is unsafe")
            content = path.read_bytes()
            relative = path.relative_to(source).as_posix()
            info = tarfile.TarInfo(relative)
            info.size = len(content)
            info.mode = 0o600
            info.mtime = 0
            info.uid = 0
            info.gid = 0
            info.uname = ""
            info.gname = ""
            archive.addfile(info, io.BytesIO(content))
    return {
        "name": destination.name,
        "path": f"outputs/{destination.name}",
        "filename": destination.name,
        "content_type": "application/x-tar",
        "size_bytes": destination.stat().st_size,
        "sha256": sha256_file(destination),
    }


def write_json_artifact(
    task_root: Path,
    name: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    if not isinstance(name, str) or _ARTIFACT_NAME.fullmatch(name) is None:
        raise ValueError("learned-motion JSON artifact name is invalid")
    content = canonical_json(payload) + b"\n"
    output = task_root / "outputs" / name
    if output.exists():
        raise ValueError("learned-motion JSON artifact already exists")
    output.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    output.write_bytes(content)
    return {
        "name": name,
        "path": f"outputs/{name}",
        "filename": name,
        "content_type": "application/json",
        "size_bytes": len(content),
        "sha256": sha256_bytes(content),
    }


def validate_evidence_archive(
    path: Path,
    *,
    require_model_io: bool = False,
) -> dict[str, Any]:
    """Verify complete inference evidence without extracting untrusted paths."""

    if path.is_symlink() or not path.is_file():
        raise ValueError("learned-motion evidence archive is unavailable or unsafe")
    if path.stat().st_size > MAX_EVIDENCE_ARCHIVE_BYTES:
        raise ValueError("learned-motion evidence archive exceeds its byte limit")
    records: list[dict[str, Any]] = []
    with tarfile.open(path, mode="r:") as archive:
        members = archive.getmembers()
        if not members or len(members) > MAX_EVIDENCE_MEMBERS:
            raise ValueError("learned-motion evidence archive has an invalid member count")
        by_step: dict[int, dict[str, tarfile.TarInfo]] = {}
        for member in members:
            match = _STEP_PATH.fullmatch(member.name)
            if (
                not member.isreg()
                or match is None
                or member.size < 0
                or member.size > MAX_EVIDENCE_MEMBER_BYTES
            ):
                raise ValueError("learned-motion evidence archive contains an unsafe path")
            step = int(match.group(1))
            name = match.group(2)
            step_members = by_step.setdefault(step, {})
            if name in step_members:
                raise ValueError("learned-motion evidence archive contains duplicate paths")
            step_members[name] = member
        if sorted(by_step) != list(range(len(by_step))):
            raise ValueError("learned-motion evidence steps must be contiguous from zero")
        for step, step_members in sorted(by_step.items()):
            evidence_member = step_members.get("evidence.json")
            if evidence_member is None:
                raise ValueError("learned-motion evidence step has no record")
            raw_record = _archive_member_bytes(archive, evidence_member)
            try:
                record = json.loads(raw_record)
            except json.JSONDecodeError as exc:
                raise ValueError("learned-motion evidence record is not valid JSON") from exc
            if not isinstance(record, dict) or raw_record != canonical_json(record) + b"\n":
                raise ValueError("learned-motion evidence record is not canonical JSON")
            if record.get("sequence") != step:
                raise ValueError("learned-motion evidence sequence does not match its path")
            declarations = record.get("artifacts")
            if not isinstance(declarations, dict) or "action.json" not in declarations:
                raise ValueError("learned-motion evidence record has no policy action")
            expected_names = {"evidence.json", *declarations}
            if set(step_members) != expected_names:
                raise ValueError("learned-motion evidence files do not match their record")
            if require_model_io and not {"model_input.bin", "model_output.bin"} <= set(
                declarations
            ):
                raise ValueError("learned-motion evidence is missing raw model input or output")
            for name, declaration in declarations.items():
                if not isinstance(declaration, dict):
                    raise ValueError("learned-motion evidence declaration is malformed")
                content = _archive_member_bytes(archive, step_members[name])
                if declaration != {
                    "bytes": len(content),
                    "sha256": sha256_bytes(content),
                }:
                    raise ValueError("learned-motion evidence artifact integrity failed")
            records.append(record)
    return {
        "inference_count": len(records),
        "manifest_sha256": sha256_bytes(canonical_json(records)),
        "archive_sha256": sha256_file(path),
        "archive_size_bytes": path.stat().st_size,
    }


def _archive_member_bytes(archive: tarfile.TarFile, member: tarfile.TarInfo) -> bytes:
    source = archive.extractfile(member)
    if source is None:
        raise ValueError("learned-motion evidence archive member is unreadable")
    content = source.read(member.size + 1)
    if len(content) != member.size:
        raise ValueError("learned-motion evidence archive member is truncated")
    return content


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


__all__ = [
    "FileEvidenceSink",
    "MAX_EVIDENCE_BYTES",
    "MAX_EVIDENCE_ARCHIVE_BYTES",
    "MAX_EVIDENCE_MEMBER_BYTES",
    "canonical_json",
    "sha256_bytes",
    "sha256_file",
    "write_evidence_archive",
    "write_json_artifact",
    "validate_evidence_archive",
]
