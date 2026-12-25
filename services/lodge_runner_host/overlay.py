"""Lay a draft's source files over an extracted bundle.

The overlay is a JSON document, ``{"files": {path: text}, "delete": [path]}``. Its paths follow
the archive rules: relative, no ``..``, no backslash. A path is never written through a
symbolic link or over a directory, so an overlay cannot reach outside the bundle directory.
"""

from __future__ import annotations

import json
from pathlib import Path

from .archive import UnsafeArchiveError, normalize_member_name
from .errors import PreparationError

MAX_OVERLAY_FILES = 1000


def _target(root: Path, name: str) -> Path:
    try:
        normal = normalize_member_name(name)
    except UnsafeArchiveError as exc:
        raise PreparationError(f"draft source rejected: {exc}") from exc
    if not normal:
        raise PreparationError("draft source rejected: a file has an empty path")
    target = root / normal
    current = root
    for segment in normal.split("/")[:-1]:
        current = current / segment
        if current.is_symlink():
            raise PreparationError(f"draft source rejected: {normal!r} passes through a link")
    if target.is_symlink() or target.is_dir():
        raise PreparationError(f"draft source rejected: {normal!r} is a link or a directory")
    if not target.resolve().is_relative_to(root.resolve()):
        raise PreparationError(f"draft source rejected: {normal!r} escapes the bundle")
    return target


def apply_overlay(bundle_dir: Path, overlay_file: Path) -> None:
    try:
        document = json.loads(overlay_file.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise PreparationError(f"draft source is not valid JSON: {exc}") from exc
    files = document.get("files") if isinstance(document, dict) else None
    deleted = document.get("delete") if isinstance(document, dict) else None
    if not isinstance(files, dict) or not isinstance(deleted, list):
        raise PreparationError("draft source must hold files and delete lists")
    if len(files) + len(deleted) > MAX_OVERLAY_FILES:
        raise PreparationError(f"draft source touches more than {MAX_OVERLAY_FILES} files")
    if not all(isinstance(name, str) and isinstance(text, str) for name, text in files.items()):
        raise PreparationError("draft source files must map paths to text")
    if not all(isinstance(name, str) for name in deleted):
        raise PreparationError("draft source deletions must be paths")
    for name in deleted:
        target = _target(bundle_dir, name)
        if target.exists():
            target.unlink()
    for name, text in files.items():
        target = _target(bundle_dir, name)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")


__all__ = ["apply_overlay"]
