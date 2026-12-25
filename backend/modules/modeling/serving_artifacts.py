"""Publish verified model bytes for isolated Azure serving runtimes."""

from __future__ import annotations

import contextvars
import hashlib
import json
import os
import threading
import uuid
from dataclasses import dataclass
from typing import IO, Any
from urllib.parse import quote

from backend.config import settings
from backend.core.middleware.tenant_context import tenant_scope
from backend.modules.object_storage import AzureBlobBackend, get_object_storage


class ModelServingArtifactError(RuntimeError):
    """A serving bundle is missing, corrupt, or cannot be published."""


def serving_storage_key(tenant_id: uuid.UUID, logical_key: str, artifact_sha256: str) -> str:
    """Return the physical, tenant-isolated key exposed to model runtimes."""

    return f"model-serving/tenants/{tenant_id}/sha256/{artifact_sha256}/{logical_key}"


def serving_blob_url(tenant_id: uuid.UUID, logical_key: str, artifact_sha256: str) -> str:
    if settings.object_storage_backend != "azure":
        raise ModelServingArtifactError("Live Azure serving requires Azure Blob storage")
    account = settings.object_storage_azure_account_url.rstrip("/")
    container = settings.object_storage_azure_container.strip("/")
    if not account.startswith("https://") or not container:
        raise ModelServingArtifactError("Azure model-serving storage is not configured")
    physical_key = serving_storage_key(tenant_id, logical_key, artifact_sha256)
    return f"{account}/{quote(container, safe='')}/{quote(physical_key, safe='/')}"


def _raw_serving_storage() -> AzureBlobBackend:
    """Return the provider-encrypted store used only for immutable serving copies."""

    return AzureBlobBackend(
        account_url=settings.object_storage_azure_account_url or None,
        container=settings.object_storage_azure_container,
        connection_string=settings.object_storage_azure_connection_string or None,
    )


@dataclass
class _HashingWriter:
    destination: IO[bytes]
    digest: Any
    size: int = 0

    def write(self, payload: bytes) -> int:
        written = self.destination.write(payload)
        self.digest.update(payload[:written])
        self.size += written
        return written


def _publish_one(
    *,
    source: Any,
    target: Any,
    tenant_id: uuid.UUID,
    logical_key: str,
    expected_sha256: str,
    expected_size: int,
    content_type: str | None = None,
) -> None:
    physical_key = serving_storage_key(tenant_id, logical_key, expected_sha256)
    if target.exists(physical_key):
        if target.stored_size(physical_key) != expected_size:
            raise ModelServingArtifactError(
                f"Published serving artifact has the wrong size: {logical_key}"
            )
        return
    read_fd, write_fd = os.pipe()
    reader = os.fdopen(read_fd, "rb", buffering=0)
    writer_stream = os.fdopen(write_fd, "wb", buffering=0)
    writer = _HashingWriter(writer_stream, hashlib.sha256())
    source_errors: list[BaseException] = []

    def stream_source() -> None:
        try:
            source.download_to(logical_key, writer)
        except BaseException as exc:
            source_errors.append(exc)
        finally:
            writer_stream.close()

    tenant_context = contextvars.copy_context()
    producer = threading.Thread(
        target=tenant_context.run,
        args=(stream_source,),
        name="model-artifact-stream",
        daemon=True,
    )
    producer.start()
    try:
        target.put(physical_key, reader, content_type=content_type)
    except BaseException:
        reader.close()
        producer.join()
        target.delete(physical_key)
        raise
    finally:
        reader.close()
    producer.join()
    if source_errors:
        target.delete(physical_key)
        raise ModelServingArtifactError(
            f"Model artifact could not be read: {logical_key}"
        ) from source_errors[0]
    actual_sha256 = writer.digest.hexdigest()
    if writer.size != expected_size or actual_sha256 != expected_sha256:
        target.delete(physical_key)
        raise ModelServingArtifactError(
            f"Model artifact failed integrity verification: {logical_key}"
        )


def publish_serving_bundle(
    *,
    tenant_id: uuid.UUID,
    manifest_key: str,
    manifest_sha256: str,
) -> str:
    """Publish one encrypted Lodge bundle as immutable runtime-readable bytes.

    General object storage remains tenant-scoped and application-encrypted. The
    copy under ``model-serving/`` is plaintext to Lodge but still encrypted by
    Azure Storage at rest, content-addressed, tenant-isolated, and readable only
    by the model-serving managed identity.
    """

    with tenant_scope(tenant_id):
        source = get_object_storage()
        manifest_bytes = source.get(manifest_key)
    if hashlib.sha256(manifest_bytes).hexdigest() != manifest_sha256:
        raise ModelServingArtifactError("Serving manifest failed integrity verification")
    try:
        manifest = json.loads(manifest_bytes)
    except json.JSONDecodeError as exc:
        raise ModelServingArtifactError("Serving manifest is not valid JSON") from exc
    artifact_rows = [manifest.get("artifact"), *(manifest.get("artifacts") or [])]
    unique: dict[str, dict[str, Any]] = {}
    for row in artifact_rows:
        if not isinstance(row, dict):
            raise ModelServingArtifactError("Serving manifest contains an invalid artifact")
        logical_key = str(row.get("storage_key") or "")
        sha256 = str(row.get("sha256") or "")
        size = int(row.get("size_bytes") or 0)
        if not logical_key or len(sha256) != 64 or size < 1:
            raise ModelServingArtifactError("Serving manifest artifact metadata is incomplete")
        unique[logical_key] = row

    target = _raw_serving_storage()
    with tenant_scope(tenant_id):
        source = get_object_storage()
        for logical_key, row in unique.items():
            _publish_one(
                source=source,
                target=target,
                tenant_id=tenant_id,
                logical_key=logical_key,
                expected_sha256=str(row["sha256"]),
                expected_size=int(row["size_bytes"]),
            )
    _publish_one(
        source=_BytesSource(manifest_key, manifest_bytes),
        target=target,
        tenant_id=tenant_id,
        logical_key=manifest_key,
        expected_sha256=manifest_sha256,
        expected_size=len(manifest_bytes),
        content_type="application/json",
    )
    return serving_blob_url(tenant_id, manifest_key, manifest_sha256)


class _BytesSource:
    def __init__(self, key: str, payload: bytes) -> None:
        self.key = key
        self.payload = payload

    def download_to(self, key: str, destination: IO[bytes]) -> int:
        if key != self.key:
            raise ModelServingArtifactError("Serving manifest source key changed")
        return destination.write(self.payload)


__all__ = [
    "ModelServingArtifactError",
    "publish_serving_bundle",
    "serving_blob_url",
    "serving_storage_key",
]
