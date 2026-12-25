"""Stage a self-hosted run's inputs in Lodge object storage.

An Azure ML run stages into the Azure ML datastore; a self-hosted run stages
into Lodge's own object storage, from which the runner downloads through
signed capability URLs. Every staged input is recorded with its exact size and
SHA-256 so the runner verifies what it received:

* a video is served from its stored file blob; its digest is the file's
  recorded content hash, or is computed here when the file has none;
* a context table snapshot is exported as Parquet, exactly as admitted;
* the code bundle is the approved version's own artifact.

The runner writes its outputs under the run's ``output_prefix``. Finalization
reads them through :class:`RunOutputStaging`, which presents Lodge storage
under the same ``runs/{run_id}/outputs`` layout the Azure ML datastore uses.
"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Iterator
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import IO, Any, Optional, Union

from sqlmodel import Session

from backend.models.file_asset import FileAsset
from backend.models.modeling.lifecycle import ModelRun, ModelVersion
from backend.modules.modeling.staging import ModelInputStagingError, export_input
from backend.modules.object_storage import (
    ObjectStorageBackend,
    ObjectStorageHealth,
    StorageUsage,
    StoredObject,
    get_object_storage,
)

_READ_CHUNK = 1024 * 1024
#: Lodge storage keys the Azure ML datastore layout ``runs/...`` maps onto.
RUN_STORAGE_ROOT = "models/"


class _DigestSink:
    def __init__(self) -> None:
        self.digest = hashlib.sha256()
        self.size = 0

    def write(self, data: bytes) -> int:
        self.digest.update(data)
        self.size += len(data)
        return len(data)


def _file_digest(path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(_READ_CHUNK), b""):
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


def _stage_video(session: Session, binding: dict[str, Any]) -> dict[str, Any]:
    file_asset = session.get(FileAsset, uuid.UUID(str(binding["file_id"])))
    if file_asset is None or file_asset.blob_key != binding["storage_reference"]:
        raise ModelInputStagingError(f"Admitted {binding['role']} video no longer exists")
    sha256 = binding.get("content_sha256")
    size = int(binding["size_bytes"])
    if not sha256:
        sink = _DigestSink()
        get_object_storage().download_to(file_asset.blob_key, sink)  # type: ignore[arg-type]
        if sink.size != size:
            raise ModelInputStagingError(
                f"Stored {binding['role']} video is {sink.size} bytes but {size} were admitted"
            )
        sha256 = sink.digest.hexdigest()
    return {
        "role": binding["role"],
        "kind": "video",
        "key": file_asset.blob_key,
        "content_type": binding["content_type"],
        "size_bytes": size,
        "sha256": sha256,
        "duration_seconds": binding.get("duration_seconds"),
        "filename": binding["filename"],
    }


def _stage_table(session: Session, run: ModelRun, binding: dict[str, Any]) -> dict[str, Any]:
    run_root = run.output_prefix.rsplit("/", 1)[0]
    key = f"{run_root}/inputs/{binding['role']}-{binding['transaction_id']}.parquet"
    with TemporaryDirectory(prefix="lodge-model-input-") as tmp:
        path = Path(tmp) / "input.parquet"
        export_input(session, binding, path)
        sha256, size = _file_digest(path)
        with path.open("rb") as handle:
            get_object_storage().put(key, handle, content_type="application/x-parquet")
    return {
        "role": binding["role"],
        "kind": "datatable",
        "key": key,
        "content_type": "application/x-parquet",
        "size_bytes": size,
        "sha256": sha256,
        "duration_seconds": None,
        "filename": f"{binding['role']}.parquet",
        "row_count": binding.get("row_count"),
    }


def stage_self_hosted_inputs(session: Session, run: ModelRun) -> dict[str, Any]:
    """The staged bundle and inputs a runner downloads; caller binds storage scope."""

    version = (
        session.get(ModelVersion, run.source_model_version_id)
        if run.source_model_version_id is not None
        else None
    )
    # Only batch prediction needs an approved version; an evaluation or training run
    # exists to produce the evidence approval is judged on.
    allowed = {"approved"} if run.run_kind == "batch_predict" else {"approved", "candidate"}
    if version is None or version.state not in allowed:
        raise ModelInputStagingError(
            "The run's model version is missing, retired, or no longer approved"
        )
    bundle_summary = (version.training_summary or {}).get("bundle", {})
    bundle_format = bundle_summary.get("format")
    if bundle_format not in {"tar.gz", "zip"}:
        raise ModelInputStagingError("The run's model version has no uploaded code bundle")
    inputs = [
        _stage_video(session, binding)
        if binding.get("kind") == "video"
        else _stage_table(session, run, binding)
        for binding in run.input_bindings
    ]
    overlay = (run.run_spec or {}).get("source_overlay")
    return {
        "overlay": (
            {
                "key": overlay["key"],
                "sha256": overlay["sha256"],
                "size_bytes": overlay["size_bytes"],
            }
            if isinstance(overlay, dict)
            else None
        ),
        "bundle": {
            "model_version_id": str(version.id),
            "version": version.version,
            "key": version.artifact_key,
            "sha256": version.artifact_sha256,
            "size_bytes": version.artifact_size_bytes,
            "extracted_bytes": bundle_summary.get("extracted_bytes"),
            "format": bundle_format,
        },
        "inputs": inputs,
    }


def run_output_key(run: ModelRun, name: str) -> str:
    return f"{run.output_prefix}/{name}"


class RunOutputStaging(ObjectStorageBackend):
    """Lodge object storage seen through the Azure ML datastore's ``runs/`` layout.

    Run outputs live at ``models/runs/{run_id}/outputs/...``; finalization
    reads ``runs/{run_id}/outputs/...`` from its staging backend.
    """

    def __init__(self, inner: ObjectStorageBackend) -> None:
        self._inner = inner

    def _key(self, key: str) -> str:
        return RUN_STORAGE_ROOT + key

    def put(
        self, key: str, data: Union[bytes, IO[bytes]], *, content_type: Optional[str] = None
    ) -> StoredObject:
        return self._inner.put(self._key(key), data, content_type=content_type)

    def get(self, key: str) -> bytes:
        return self._inner.get(self._key(key))

    def download_to(self, key: str, destination: IO[bytes]) -> int:
        return self._inner.download_to(self._key(key), destination)

    def stored_size(self, key: str) -> int:
        return self._inner.stored_size(self._key(key))

    def delete(self, key: str) -> None:
        self._inner.delete(self._key(key))

    def exists(self, key: str) -> bool:
        return self._inner.exists(self._key(key))

    def usage(self, *, complete: bool = False) -> StorageUsage:
        return self._inner.usage_for_prefix(RUN_STORAGE_ROOT, complete=complete)

    def health_check(self) -> ObjectStorageHealth:
        return self._inner.health_check()

    def generate_download_url(self, key: str, *, expires_in_seconds: int = 300) -> str:
        return self._inner.generate_download_url(
            self._key(key), expires_in_seconds=expires_in_seconds
        )

    def list(self, prefix: str = "") -> Iterator[str]:
        for key in self._inner.list(self._key(prefix)):
            yield key[len(RUN_STORAGE_ROOT) :]


__all__ = [
    "RunOutputStaging",
    "run_output_key",
    "stage_self_hosted_inputs",
]
