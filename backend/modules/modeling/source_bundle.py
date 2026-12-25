"""Move a model's source between its editable draft and code bundles.

``seed_from_version`` reads a version's bundle into a draft, ``seed_from_template`` starts one
from the reference model, and ``build_archive`` packs a draft over its base bundle into a new
archive that registration inspects like any uploaded bundle. A base bundle can be as large as
``model_bundle_max_bytes``, so both read it as a stream straight from storage and run in a
model bundle job, never inside a request. ``checkpoint(bytes_read)`` is called as the base is
read, so the job can report progress and stop when it is cancelled.
"""

from __future__ import annotations

import io
import shutil
import tarfile
import tempfile
import zipfile
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import IO

from backend.models.modeling.lifecycle import ModelAsset, ModelVersion
from backend.modules.library.transfers.blob_stream import CHUNK_BYTES, ObjectReadStream
from backend.modules.modeling.bundle_archive import BundleError, member_path
from backend.modules.modeling.errors import ModelAdmissionError
from backend.modules.modeling.source_draft import (
    MAX_FILE_BYTES,
    MAX_FILES,
    MAX_TREE_BYTES,
    BaseEntry,
    SourceTree,
    clean_path,
)
from backend.modules.modeling.source_template import FILES as TEMPLATE_FILES
from backend.modules.object_storage import (
    ObjectStorageError,
    get_object_storage,
    project_storage_scope,
)

_COPY_CHUNK = 1024 * 1024


@dataclass(frozen=True)
class _Member:
    path: str
    size: int
    mode: int
    is_regular: bool
    read: object  # callable returning the member's bytes; only used for regular files


def _tar_members(handle: IO[bytes]) -> Iterator[_Member]:
    with tarfile.open(fileobj=handle, mode="r:gz") as archive:
        for info in archive:
            path = member_path(info.name)
            if path == "." or info.isdir():
                continue
            yield _Member(
                path=path,
                size=info.size,
                mode=info.mode & 0o777 or 0o644,
                is_regular=info.isreg(),
                read=lambda info=info, archive=archive: archive.extractfile(info).read(),  # type: ignore[union-attr]
            )


def _zip_members(handle: IO[bytes]) -> Iterator[_Member]:
    with zipfile.ZipFile(handle) as archive:
        for info in archive.infolist():
            if info.is_dir():
                continue
            mode = (info.external_attr >> 16) & 0o777
            yield _Member(
                path=member_path(info.filename),
                size=info.file_size,
                mode=mode or 0o644,
                is_regular=True,
                read=lambda info=info, archive=archive: archive.read(info),
            )


def _bundle_format(version: ModelVersion) -> str:
    fmt = ((version.training_summary or {}).get("bundle") or {}).get("format")
    if fmt not in {"tar.gz", "zip"}:
        raise ModelAdmissionError(
            "source_base_not_a_bundle",
            "This version has no code bundle to start a draft from",
            status_code=409,
        )
    return str(fmt)


#: Called with the number of base-bundle bytes read so far.
BaseProgress = Callable[[int], None]


class _CountingReads(ObjectReadStream):
    def __init__(self, reader, progress: BaseProgress) -> None:
        super().__init__(reader, lambda: progress(self.read_bytes))
        self.read_bytes = 0

    def _readinto(self, buffer) -> int:
        count = super()._readinto(buffer)
        self.read_bytes += count
        return count


def _open_base(model: ModelAsset, version: ModelVersion, progress: BaseProgress) -> IO[bytes]:
    """The version's bundle as a seekable stream over storage (bind the storage scope)."""

    try:
        reader = get_object_storage().range_reader(version.artifact_key)
    except ObjectStorageError as exc:
        raise ModelAdmissionError(
            "source_unavailable",
            "The version's bundle could not be read from storage",
            status_code=503,
        ) from exc
    if reader.size != version.artifact_size_bytes:
        raise ModelAdmissionError(
            "source_unavailable",
            "The version's bundle in storage does not match its recorded size",
            status_code=503,
        )
    return io.BufferedReader(_CountingReads(reader, progress), CHUNK_BYTES)


def _text_of(member: _Member) -> str | None:
    if not member.is_regular or member.size > MAX_FILE_BYTES:
        return None
    try:
        text = member.read().decode("utf-8")  # type: ignore[operator]
    except UnicodeDecodeError:
        return None
    return None if "\x00" in text else text


def seed_from_version(
    model: ModelAsset, version: ModelVersion, progress: BaseProgress
) -> SourceTree:
    """A draft holding the text files of ``version``'s bundle; everything else stays in the base."""

    fmt = _bundle_format(version)
    tree = SourceTree(revision=0, base_version_id=version.id)
    total = 0
    with project_storage_scope(model.tenant_id, model.project_id):
        spool = _open_base(model, version, progress)
    with spool:
        try:
            members = _tar_members(spool) if fmt == "tar.gz" else _zip_members(spool)
            for member in members:
                text = _text_of(member)
                size = len(text.encode("utf-8")) if text is not None else 0
                editable = False
                if text is not None:
                    try:
                        clean_path(member.path)
                        editable = len(tree.files) < MAX_FILES and total + size <= MAX_TREE_BYTES
                    except ModelAdmissionError:
                        editable = False
                if editable and text is not None:
                    tree.files[member.path] = text
                    total += size
                tree.base_entries.append(
                    BaseEntry(
                        path=member.path,
                        size_bytes=member.size,
                        editable=editable,
                        mode=member.mode,
                    )
                )
        except (
            BundleError,
            tarfile.TarError,
            zipfile.BadZipFile,
            OSError,
            ObjectStorageError,
        ) as exc:
            raise ModelAdmissionError(
                "source_base_unreadable", f"The version's bundle could not be read: {exc}"
            ) from exc
    return tree


def seed_from_template() -> SourceTree:
    return SourceTree(revision=0, base_version_id=None, files=dict(TEMPLATE_FILES))


def rebased(tree: SourceTree, version: ModelVersion) -> SourceTree:
    """The draft after its content became ``version``: that version is the new base."""

    kept = [entry for entry in tree.base_entries if not entry.editable]
    editable = [
        BaseEntry(
            path=path, size_bytes=len(text.encode("utf-8")), editable=True, mode=tree.mode_of(path)
        )
        for path, text in sorted(tree.files.items())
    ]
    return SourceTree(
        revision=tree.revision,
        base_version_id=version.id,
        base_entries=[*kept, *editable],
        files=tree.files,
    )


def _write_tar(base: IO[bytes] | None, tree: SourceTree, target: IO[bytes]) -> None:
    replaced = set(tree.files) | set(tree.deleted_paths)
    with tarfile.open(fileobj=target, mode="w:gz", compresslevel=3) as out:
        if base is not None:
            with tarfile.open(fileobj=base, mode="r:gz") as source:
                for info in source:
                    path = member_path(info.name)
                    if path in replaced:
                        continue
                    out.addfile(info, source.extractfile(info) if info.isreg() else None)
        for path, text in sorted(tree.files.items()):
            payload = text.encode("utf-8")
            info = tarfile.TarInfo(path)
            info.size = len(payload)
            info.mode = tree.mode_of(path)
            out.addfile(info, io.BytesIO(payload))


def _write_zip(base: IO[bytes] | None, tree: SourceTree, target: IO[bytes]) -> None:
    replaced = set(tree.files) | set(tree.deleted_paths)
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as out:
        if base is not None:
            with zipfile.ZipFile(base) as source:
                for info in source.infolist():
                    if not info.is_dir() and member_path(info.filename) in replaced:
                        continue
                    if info.is_dir():
                        out.writestr(info, b"")
                        continue
                    copy = zipfile.ZipInfo(info.filename, info.date_time)
                    copy.compress_type = info.compress_type
                    copy.external_attr = info.external_attr
                    with source.open(info) as data, out.open(copy, "w", force_zip64=True) as sink:
                        shutil.copyfileobj(data, sink, _COPY_CHUNK)
        for path, text in sorted(tree.files.items()):
            info = zipfile.ZipInfo(path)
            info.external_attr = tree.mode_of(path) << 16
            out.writestr(info, text.encode("utf-8"), compress_type=zipfile.ZIP_DEFLATED)


def build_archive(
    model: ModelAsset,
    tree: SourceTree,
    base_version: ModelVersion | None,
    progress: BaseProgress,
) -> tuple[IO[bytes], str]:
    """The draft laid over its base bundle as a new archive (a temp file) and its format."""

    fmt = _bundle_format(base_version) if base_version is not None else "zip"
    archive = tempfile.TemporaryFile(prefix="lodge-model-build-")
    try:
        if base_version is None:
            base_file = None
        else:
            with project_storage_scope(model.tenant_id, model.project_id):
                base_file = _open_base(model, base_version, progress)
        try:
            if fmt == "tar.gz":
                _write_tar(base_file, tree, archive)
            else:
                _write_zip(base_file, tree, archive)
        finally:
            if base_file is not None:
                base_file.close()
    except (BundleError, tarfile.TarError, zipfile.BadZipFile, OSError, ObjectStorageError) as exc:
        archive.close()
        raise ModelAdmissionError(
            "source_build_failed", f"The bundle could not be built: {exc}"
        ) from exc
    except BaseException:
        archive.close()
        raise
    archive.seek(0)
    return archive, fmt


__all__ = ["build_archive", "rebased", "seed_from_template", "seed_from_version"]
