"""Copy, hash, inspect and store a model code bundle without touching the database.

Staging is the slow part of registering a bundle: it passes over every byte three times.
Keeping it free of database work lets a caller stage with no transaction open and then
record the version in a short one (``artifact_versions.record_bundle_version``).
"""

from __future__ import annotations

import hashlib
import io
import logging
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from typing import IO, Any

from backend.config import settings
from backend.core.runtime import RunLeaseLost
from backend.models.modeling.lifecycle import ModelAsset
from backend.modules.modeling.bundle_archive import (
    BundleError,
    BundleFormat,
    BundleInspection,
    bundle_format,
    inspect_bundle,
)
from backend.modules.modeling.errors import ModelAdmissionError
from backend.modules.object_storage import ObjectStorageError, get_object_storage
from backend.modules.object_storage.base import ObjectStorageBackend
from backend.modules.object_storage.streaming import CheckedFile, verify_upload

logger = logging.getLogger(__name__)

_COPY_CHUNK = 1024 * 1024
_ARTIFACT_EXTENSIONS = {"tar.gz": "tar.gz", "zip": "zip"}


#: How many times staging passes over a bundle's bytes: copy and hash, inspect, store.
STAGE_PASSES = 3
#: ``(bytes done across all passes, phase)`` as staging moves through a bundle.
StageProgress = Callable[[int, str], None]


class _Meter:
    """Counts bytes through one pass and reports them, checking the caller's checkpoint."""

    def __init__(
        self,
        checkpoint: Callable[[], None],
        progress: StageProgress | None,
        *,
        offset: int,
        phase: str,
    ) -> None:
        self.checkpoint, self.progress = checkpoint, progress
        self.offset, self.phase, self.count = offset, phase, 0

    def advance(self, count: int) -> None:
        self.checkpoint()
        self.count += count
        if self.progress is not None:
            self.progress(self.offset + self.count, self.phase)


class _HashingWriter:
    """Write-through file wrapper that hashes and counts what passes through it.

    It refuses bytes past ``limit``, so a source longer than its recorded size cannot fill
    the temporary disk the job reserved for that size.
    """

    def __init__(self, target: IO[bytes], meter: _Meter, limit: int) -> None:
        self.target = target
        self.meter = meter
        self.limit = limit
        self.digest = hashlib.sha256()
        self.size = 0

    def write(self, data: bytes) -> int:
        if self.size + len(data) > self.limit:
            raise _size_mismatch()
        self.digest.update(data)
        self.size += len(data)
        written = self.target.write(data)
        self.meter.advance(len(data))
        return written


class _MeteredFile(CheckedFile):
    """A seekable read view of a local file that reports each read to a meter."""

    def __init__(self, stream: IO[bytes], meter: _Meter) -> None:
        super().__init__(stream, meter.checkpoint)
        self.meter = meter

    def _readinto(self, buffer) -> int:
        count = super()._readinto(buffer)
        self.meter.advance(count)
        return count


def _size_mismatch() -> ModelAdmissionError:
    return ModelAdmissionError(
        "bundle_size_mismatch",
        "The stored bundle does not match its recorded size",
        status_code=409,
    )


def check_bundle_model(model: ModelAsset) -> None:
    if model.task_type != "video_events":
        raise ModelAdmissionError(
            "uploaded_artifact_unsupported",
            "Only video events models take an uploaded code bundle",
            status_code=409,
        )


def check_bundle_size(size_bytes: int) -> None:
    limit = settings.model_bundle_max_bytes
    if size_bytes > limit:
        raise ModelAdmissionError(
            "bundle_too_large",
            f"The bundle is {size_bytes} bytes. The limit is {limit} bytes.",
            status_code=413,
        )


@dataclass(frozen=True)
class BundleSource:
    """Where a bundle's bytes come from: a project file, a runner output, or an editor build.

    Exactly one of ``write_to`` (streams the bytes into a writer, copied to a temporary file)
    and ``local_file`` (a seekable local file already holding them, read in place) is set.
    """

    filename: str
    size_bytes: int
    #: Recorded under ``training_summary.bundle`` so a version says where its code came from.
    origin: dict[str, Any]
    write_to: Callable[[IO[bytes]], object] | None = None
    local_file: IO[bytes] | None = None
    expected_sha256: str | None = None
    checkpoint: Callable[[], None] | None = None

    def __post_init__(self) -> None:
        if (self.write_to is None) == (self.local_file is None):
            raise ValueError("A bundle source has exactly one of write_to and local_file")


@dataclass(frozen=True)
class StagedBundle:
    """A bundle whose bytes are verified, inspected and stored, with no version recorded yet."""

    source: BundleSource
    sha256: str
    size: int
    inspection: BundleInspection
    artifact_key: str
    manifest_key: str
    #: Keys this staging stored, rather than found already stored. The recording transaction
    #: owns them: they are deleted if it rolls back (see ``own_staged_objects``).
    created_keys: tuple[str, ...]


def _hash_local(handle: IO[bytes], meter: _Meter) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    handle.seek(0)
    while data := handle.read(_COPY_CHUNK):
        digest.update(data)
        size += len(data)
        meter.advance(len(data))
    return digest.hexdigest(), size


def _put_once(
    storage: ObjectStorageBackend,
    key: str,
    payload: Any,
    size: int,
    content_type: str,
    created: list[str],
) -> None:
    """Store a content-addressed object unless an identical-length one is already there.

    The key names its content, so an existing complete object is these bytes: a retry
    after a failure, or a concurrent registration of the same bundle, reuses it. A key
    written here is noted in ``created`` before the write, so a write that fails part way
    is cleaned up with the rest.
    """

    if storage.exists(key) and storage.range_reader(key).size == size:
        return
    created.append(key)
    stored = storage.put(key, payload, content_type=content_type)
    verify_upload(storage, key, stored, size)


def _discard(storage: ObjectStorageBackend, keys: list[str]) -> None:
    for key in keys:
        try:
            storage.delete(key)
        except (ObjectStorageError, OSError):
            logger.exception("Could not remove %s after a failed bundle staging", key)


def _stage_spool(
    model: ModelAsset,
    source: BundleSource,
    spool: IO[bytes],
    fmt: BundleFormat,
    progress: StageProgress | None,
) -> StagedBundle:
    checkpoint = source.checkpoint or (lambda: None)
    size_total = source.size_bytes

    def meter(index: int, phase: str) -> _Meter:
        return _Meter(checkpoint, progress, offset=index * size_total, phase=phase)

    if source.write_to is not None:
        writer = _HashingWriter(spool, meter(0, "Copying the bundle"), limit=size_total)
        source.write_to(writer)  # type: ignore[arg-type]
        sha256, size = writer.digest.hexdigest(), writer.size
    else:
        sha256, size = _hash_local(spool, meter(0, "Hashing the bundle"))
    if size != source.size_bytes:
        raise _size_mismatch()
    if source.expected_sha256 is not None and sha256 != source.expected_sha256:
        raise ModelAdmissionError(
            "bundle_hash_mismatch",
            "The bundle's SHA-256 does not match the one reported for it",
            status_code=409,
        )
    with io.BufferedReader(_MeteredFile(spool, meter(1, "Checking the bundle"))) as stream:
        inspection = inspect_bundle(
            stream, fmt=fmt, max_extracted_bytes=settings.model_bundle_max_extracted_bytes
        )
    storage = get_object_storage()
    artifact_key = f"models/{model.id}/artifacts/{sha256}.{_ARTIFACT_EXTENSIONS[fmt]}"
    manifest_sha = hashlib.sha256(inspection.manifest_bytes).hexdigest()
    manifest_key = f"models/{model.id}/manifests/{manifest_sha}.json"
    created: list[str] = []
    try:
        spool.seek(0)
        with io.BufferedReader(_MeteredFile(spool, meter(2, "Storing the bundle"))) as stream:
            content_type = "application/gzip" if fmt == "tar.gz" else "application/zip"
            _put_once(storage, artifact_key, stream, size, content_type, created)
        checkpoint()
        _put_once(
            storage,
            manifest_key,
            inspection.manifest_bytes,
            len(inspection.manifest_bytes),
            "application/json",
            created,
        )
        checkpoint()
    except RunLeaseLost:
        # Another attempt owns the job now and may already be using these objects.
        raise
    except BaseException:
        _discard(storage, created)
        raise
    return StagedBundle(
        source=source,
        sha256=sha256,
        size=size,
        inspection=inspection,
        artifact_key=artifact_key,
        manifest_key=manifest_key,
        created_keys=tuple(created),
    )


def stage_bundle(
    model: ModelAsset, source: BundleSource, *, progress: StageProgress | None = None
) -> StagedBundle:
    """Copy, hash, inspect and store a bundle's bytes; touches no database row.

    The caller binds the project storage scope. Objects this call stores are removed if it
    fails; on success the caller hands them to the recording transaction with
    ``own_staged_objects``, which removes them if no version is recorded. Stored objects are
    content-addressed under the model, so a crash between staging and recording leaves bytes
    a retry of the same bundle reuses, and the model's storage removal clears them.
    """

    check_bundle_model(model)
    check_bundle_size(source.size_bytes)
    try:
        fmt = bundle_format(source.filename)
        if source.local_file is not None:
            return _stage_spool(model, source, source.local_file, fmt, progress)
        with tempfile.TemporaryFile(prefix="lodge-model-bundle-") as spool:
            return _stage_spool(model, source, spool, fmt, progress)
    except BundleError as exc:
        raise ModelAdmissionError("bundle_invalid", str(exc)) from exc
    except (ObjectStorageError, OSError) as exc:
        raise ModelAdmissionError(
            "bundle_storage_unavailable",
            "The bundle could not be copied into model storage. No version was created.",
            status_code=503,
        ) from exc


__all__ = [
    "STAGE_PASSES",
    "BundleSource",
    "StageProgress",
    "StagedBundle",
    "check_bundle_model",
    "check_bundle_size",
    "stage_bundle",
]
