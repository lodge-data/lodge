"""Versioned JSONL dataset snapshots for foundry artifacts.

A snapshot is a directory: one or more JSONL files plus a manifest that
records counts, content hashes, the extraction prompt/schema version, and
arbitrary provenance. Snapshots are immutable once written; training runs
reference a snapshot by name and verify hashes before use. Upload to
Azure Blob happens at training time (the trainer copies the snapshot
directory); this module is deliberately network-free.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Iterable, Iterator

MANIFEST_NAME = "manifest.json"


def write_jsonl(path: Path, rows: Iterable[dict[str, Any]]) -> tuple[int, str]:
    """Write rows as JSONL; returns (row_count, sha256 of file content)."""

    path.parent.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    count = 0
    with open(path, "w", encoding="utf-8") as handle:
        for row in rows:
            line = json.dumps(row, ensure_ascii=False, sort_keys=True)
            handle.write(line + "\n")
            digest.update(line.encode("utf-8"))
            digest.update(b"\n")
            count += 1
    return count, digest.hexdigest()


def read_jsonl(path: Path) -> Iterator[dict[str, Any]]:
    with open(path, encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, start=1):
            line = line.strip()
            if not line:
                continue
            try:
                yield json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path}:{line_number}: invalid JSON") from exc


def write_snapshot_manifest(
    snapshot_dir: Path,
    *,
    files: dict[str, tuple[int, str]],
    prompt_version: str,
    provenance: dict[str, Any],
) -> dict[str, Any]:
    """Write the snapshot manifest; returns the manifest payload."""

    manifest = {
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "prompt_version": prompt_version,
        "files": {name: {"rows": rows, "sha256": sha} for name, (rows, sha) in files.items()},
        "provenance": provenance,
    }
    manifest_path = snapshot_dir / MANIFEST_NAME
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return manifest


def verify_snapshot(snapshot_dir: Path) -> dict[str, Any]:
    """Re-hash snapshot files against the manifest; raises on mismatch."""

    manifest_path = snapshot_dir / MANIFEST_NAME
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    for name, meta in manifest["files"].items():
        path = snapshot_dir / name
        digest = hashlib.sha256()
        count = 0
        with open(path, "rb") as handle:
            for line in handle:
                digest.update(line)
                if line.strip():
                    count += 1
        if digest.hexdigest() != meta["sha256"]:
            raise ValueError(f"snapshot file {name} content hash mismatch")
        if count != meta["rows"]:
            raise ValueError(f"snapshot file {name} has {count} rows; manifest says {meta['rows']}")
    return manifest


__all__ = [
    "MANIFEST_NAME",
    "read_jsonl",
    "verify_snapshot",
    "write_jsonl",
    "write_snapshot_manifest",
]
