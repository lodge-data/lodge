"""The editable source a video events model is developed from.

A draft is a tree of UTF-8 text files layered over a base version's bundle: the files the
editor can show and change, plus the base bundle's other entries (weights, binary assets,
large files), which are kept as they are. Every save writes a new immutable revision object to
model storage and moves the model row's head (``source_revision``, ``source_sha256``), so a run
or a built version names exactly the revision it used and earlier revisions stay readable.
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from dataclasses import dataclass, field
from typing import Any, cast

from sqlmodel import Session, select

from backend.models.modeling.lifecycle import ModelAsset
from backend.modules.modeling.bundle_archive import BundleError, member_path
from backend.modules.modeling.errors import ModelAdmissionError
from backend.modules.object_storage import (
    ObjectStorageError,
    get_object_storage,
    project_storage_scope,
)

MAX_FILES = 500
MAX_FILE_BYTES = 1024 * 1024
MAX_TREE_BYTES = 16 * 1024 * 1024
_PATH = re.compile(r"^[A-Za-z0-9._-]+(/[A-Za-z0-9._-]+)*$")
_MAX_PATH_CHARS = 200


@dataclass(frozen=True)
class BaseEntry:
    """One entry of the base bundle: shown in the tree, and kept unless the editor owns it."""

    path: str
    size_bytes: int
    #: True when the editor holds this file's text; the draft's copy replaces the base's.
    editable: bool
    mode: int = 0o644

    def to_json(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "size_bytes": self.size_bytes,
            "editable": self.editable,
            "mode": self.mode,
        }


@dataclass
class SourceTree:
    revision: int
    base_version_id: uuid.UUID | None
    base_entries: list[BaseEntry] = field(default_factory=list)
    files: dict[str, str] = field(default_factory=dict)

    @property
    def deleted_paths(self) -> list[str]:
        """Editable base files the draft no longer has."""

        return sorted(
            entry.path
            for entry in self.base_entries
            if entry.editable and entry.path not in self.files
        )

    def mode_of(self, path: str) -> int:
        return next((e.mode for e in self.base_entries if e.path == path), 0o644)

    def to_object(self) -> dict[str, Any]:
        return {
            "schema_version": 1,
            "revision": self.revision,
            "base_version_id": str(self.base_version_id) if self.base_version_id else None,
            "base_entries": [entry.to_json() for entry in self.base_entries],
            "files": self.files,
        }


def source_key(model_id: uuid.UUID, revision: int) -> str:
    return f"models/{model_id}/source/rev-{revision:06d}.json"


def clean_path(path: str) -> str:
    """The normalized path of an editable file, or a ModelAdmissionError saying why not."""

    try:
        normal = member_path(path)
    except BundleError as exc:
        raise ModelAdmissionError("source_path_invalid", str(exc)) from exc
    if normal != path or len(path) > _MAX_PATH_CHARS or not _PATH.fullmatch(path):
        raise ModelAdmissionError(
            "source_path_invalid",
            "A file path uses letters, digits, '.', '_' and '-', with '/' between folders",
        )
    if any(segment in {".", ".."} for segment in path.split("/")):
        raise ModelAdmissionError("source_path_invalid", "A file path cannot contain '.' or '..'")
    return path


def check_content(path: str, content: str) -> None:
    if "\x00" in content:
        raise ModelAdmissionError("source_content_invalid", f"{path} holds binary data")
    size = len(content.encode("utf-8"))
    if size > MAX_FILE_BYTES:
        raise ModelAdmissionError(
            "source_file_too_large",
            f"{path} is {size} bytes. The editor holds files up to {MAX_FILE_BYTES} bytes.",
            status_code=413,
        )


def check_tree(tree: SourceTree) -> None:
    if len(tree.files) > MAX_FILES:
        raise ModelAdmissionError(
            "source_too_many_files",
            f"A draft holds at most {MAX_FILES} files",
            status_code=413,
        )
    total = sum(len(content.encode("utf-8")) for content in tree.files.values())
    if total > MAX_TREE_BYTES:
        raise ModelAdmissionError(
            "source_too_large",
            f"The draft is {total} bytes. The limit is {MAX_TREE_BYTES} bytes.",
            status_code=413,
        )


def canonical_json(value: dict[str, Any]) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def _decode(payload: bytes) -> SourceTree:
    document = json.loads(payload)
    base = document.get("base_version_id")
    return SourceTree(
        revision=int(document["revision"]),
        base_version_id=uuid.UUID(base) if base else None,
        base_entries=[
            BaseEntry(
                path=str(entry["path"]),
                size_bytes=int(entry["size_bytes"]),
                editable=bool(entry["editable"]),
                mode=int(entry.get("mode", 0o644)),
            )
            for entry in document.get("base_entries", [])
        ],
        files=dict(document.get("files", {})),
    )


def load_tree(model: ModelAsset, revision: int | None = None) -> SourceTree | None:
    """The model's head draft (or one earlier revision); None when it has none."""

    wanted = model.source_revision if revision is None else revision
    if wanted == 0:
        return None
    try:
        with project_storage_scope(model.tenant_id, model.project_id):
            payload = get_object_storage().get(source_key(model.id, wanted))
    except ObjectStorageError as exc:
        raise ModelAdmissionError(
            "source_unavailable",
            "The model's source could not be read from storage",
            status_code=503,
        ) from exc
    if wanted == model.source_revision and revision is None and model.source_sha256:
        if hashlib.sha256(payload).hexdigest() != model.source_sha256:
            raise ModelAdmissionError(
                "source_corrupt",
                "The model's source failed its stored content hash",
                status_code=409,
            )
    tree = _decode(payload)
    if tree.base_version_id is not None:
        from sqlalchemy.orm import object_session

        from backend.modules.modeling.source_service import readable_version

        session = object_session(model)
        if session is None:
            raise ModelAdmissionError(
                "model_source_unavailable", "Open this model again", status_code=409
            )
        # Retiring the version a draft began from must not lock its author out of the draft.
        readable_version(cast(Session, session), model, tree.base_version_id)
    return tree


def load_started_tree(model: ModelAsset) -> SourceTree:
    """The head draft; a model that has none yet is told to start one."""

    tree = load_tree(model)
    if tree is None:
        raise ModelAdmissionError(
            "source_not_started", "Start the source from a version or a template first"
        )
    return tree


def locked_model(session: Session, model: ModelAsset, expected_revision: int) -> ModelAsset:
    """Lock the model row and refuse a change made against a revision that moved on."""

    locked = session.exec(
        select(ModelAsset)
        .where(ModelAsset.id == model.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).one()
    if locked.source_revision != expected_revision:
        raise ModelAdmissionError(
            "source_revision_conflict",
            "The source changed since you opened it. Reload to see the latest revision.",
            status_code=409,
        )
    return locked


def save_tree(session: Session, model: ModelAsset, tree: SourceTree) -> SourceTree:
    """Store ``tree`` as the next revision (the model row must be locked at the prior one)."""

    check_tree(tree)
    saved = SourceTree(
        revision=model.source_revision + 1,
        base_version_id=tree.base_version_id,
        base_entries=tree.base_entries,
        files=tree.files,
    )
    payload = canonical_json(saved.to_object())
    try:
        with project_storage_scope(model.tenant_id, model.project_id):
            get_object_storage().put(
                source_key(model.id, saved.revision), payload, content_type="application/json"
            )
    except ObjectStorageError as exc:
        raise ModelAdmissionError(
            "source_unavailable",
            "The source could not be saved. Nothing changed.",
            status_code=503,
        ) from exc
    model.source_revision = saved.revision
    model.source_sha256 = hashlib.sha256(payload).hexdigest()
    session.add(model)
    return saved


def write_file(
    session: Session,
    model: ModelAsset,
    *,
    path: str,
    content: str,
    expected_revision: int,
) -> SourceTree:
    path = clean_path(path)
    check_content(path, content)
    locked = locked_model(session, model, expected_revision)
    tree = load_started_tree(locked)
    if path in {entry.path for entry in tree.base_entries if not entry.editable}:
        raise ModelAdmissionError(
            "source_path_not_editable",
            f"{path} is part of the base bundle and is not text the editor can hold",
        )
    tree.files[path] = content
    return save_tree(session, locked, tree)


def delete_file(
    session: Session, model: ModelAsset, *, path: str, expected_revision: int
) -> SourceTree:
    locked = locked_model(session, model, expected_revision)
    tree = load_tree(locked)
    if tree is None or path not in tree.files:
        raise ModelAdmissionError("source_file_not_found", "File not found", status_code=404)
    del tree.files[path]
    return save_tree(session, locked, tree)


__all__ = [
    "MAX_FILES",
    "MAX_FILE_BYTES",
    "MAX_TREE_BYTES",
    "BaseEntry",
    "SourceTree",
    "canonical_json",
    "check_content",
    "check_tree",
    "clean_path",
    "delete_file",
    "load_started_tree",
    "load_tree",
    "locked_model",
    "save_tree",
    "source_key",
    "write_file",
]
