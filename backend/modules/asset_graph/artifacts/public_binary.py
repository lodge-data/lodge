"""Worker-owned construction of token-scoped public graph binaries.

The API only authorizes and serves a completed request.  This module is the
worker seam: it reads the internal blob in bounded chunks, transforms it into
a temporary destination, and publishes the destination atomically through the
configured object-storage backend.  No API module is imported here.
"""

from __future__ import annotations

import hashlib
import hmac
import tempfile
from dataclasses import dataclass
from typing import BinaryIO, Callable, Literal, cast

from sqlmodel import Session

from backend.core.middleware.tenant_context import tenant_scope
from backend.core.network.projections.binary.constants import NETWORK_GRAPH_BINARY_CONTENT_TYPE
from backend.core.network.projections.binary.public_transform import (
    PublicBinaryNodeCodec,
    PublicBinaryTransformCancelled,
    PublicTransformResult,
    transform_public_payload_to_stream,
)
from backend.core.network.projections.gated_counts import GatedProjectionCounts
from backend.models.assets.embed_tokens import AssetEmbedToken
from backend.models.workspaces.network_graph_projections import NetworkGraphProjection
from backend.modules.asset_graph.artifacts.public_binary_codec import (
    PublicGraphUnavailableError,
    PublicNodeCodec,
)
from backend.modules.asset_graph.artifacts.public_binary_headers import public_graph_header
from backend.modules.object_storage.base import ObjectStorageBackend
from backend.modules.object_storage.cleanup import delete_written_keys

PublicBinaryMode = Literal["overview", "full"]
_COPY_CHUNK_BYTES = 1024 * 1024


@dataclass(frozen=True)
class PublicArtifactBuildResult:
    """Exact public artifact facts for the durable request row."""

    transform: PublicTransformResult
    sha256: str
    blob_key: str
    published_new: bool

    @property
    def size(self) -> int:
        return self.transform.size

    @property
    def node_count(self) -> int:
        return self.transform.node_count

    @property
    def edge_count(self) -> int:
        return self.transform.edge_count


def transform_public_graph_artifact(
    source: bytes | bytearray | memoryview | BinaryIO,
    destination: BinaryIO,
    *,
    mode: PublicBinaryMode,
    session: Session,
    projection: NetworkGraphProjection,
    token: AssetEmbedToken,
    codec: PublicBinaryNodeCodec | None,
    counts: GatedProjectionCounts,
    progress_callback: Callable[[str, int, int], None] | None = None,
    cancel_check: Callable[[], bool] | None = None,
) -> PublicTransformResult:
    """Transform one internal stream into a public stream without API imports."""

    return transform_public_payload_to_stream(
        source,
        destination,
        mode=mode,
        session=session,
        projection_id=projection.id,
        codec=codec,
        build_header=lambda header: public_graph_header(
            header,
            token=token,
            projection=projection,
            counts=counts,
        ),
        progress_callback=progress_callback,
        cancel_check=cancel_check,
    )


def build_public_graph_artifact(
    *,
    storage: ObjectStorageBackend,
    source_key: str,
    session: Session,
    projection: NetworkGraphProjection,
    token: AssetEmbedToken,
    codec: PublicBinaryNodeCodec | None,
    mode: PublicBinaryMode,
    counts: GatedProjectionCounts,
    progress_callback: Callable[[str, int, int], None] | None = None,
    cancel_check: Callable[[], bool] | None = None,
    expected_source_size: int | None = None,
    expected_source_sha256: str | None = None,
    commit_metadata: Callable[[PublicArtifactBuildResult], None] | None = None,
) -> PublicArtifactBuildResult:
    """Build and publish one durable public artifact from storage keys.

    Source and destination are disk-backed temporary files.  Storage access is
    deliberately inside ``tenant_scope`` because queued worker threads do not
    inherit request contextvars and a tenant-scoped backend must fail closed.
    The output is uploaded only after transformation and hash calculation have
    completed, so a cancellation or malformed input cannot publish a partial
    object. The output key is content-addressed here, so callers cannot
    redirect a public artifact into an arbitrary storage key.
    """

    if token.tenant_id != projection.tenant_id:
        raise PermissionError("public graph token and projection belong to different tenants")

    with tenant_scope(projection.tenant_id):
        with tempfile.NamedTemporaryFile(mode="w+b") as source:
            if progress_callback is not None:
                progress_callback("source_download", 0, expected_source_size or 0)
            _check_cancel(cancel_check)
            source_size = storage.download_to(source_key, source)
            if expected_source_size is not None and source_size != expected_source_size:
                raise RuntimeError("public graph source size does not match metadata")
            if progress_callback is not None:
                progress_callback("source_download", source_size, source_size)
            source.flush()
            source.seek(0)
            if expected_source_sha256 is not None:
                source_sha256 = _sha256_file(
                    cast(BinaryIO, source),
                    progress_callback=progress_callback,
                    cancel_check=cancel_check,
                    stage="source_hash",
                )
                if not hmac.compare_digest(source_sha256, expected_source_sha256):
                    raise RuntimeError("public graph source hash does not match metadata")
                source.seek(0)
            with tempfile.NamedTemporaryFile(mode="w+b") as destination:
                transform = transform_public_graph_artifact(
                    cast(BinaryIO, source),
                    cast(BinaryIO, destination),
                    mode=mode,
                    session=session,
                    projection=projection,
                    token=token,
                    codec=codec,
                    counts=counts,
                    progress_callback=progress_callback,
                    cancel_check=cancel_check,
                )
                destination.flush()
                sha256 = _sha256_file(
                    cast(BinaryIO, destination),
                    progress_callback=progress_callback,
                    cancel_check=cancel_check,
                    stage="output_hash",
                )
                destination.seek(0)
                blob_key = f"public-graph/{token.id}/{mode}/{sha256}.bin"
                preexisting = storage.exists(blob_key)
                published = False
                try:
                    _check_cancel(cancel_check)
                    storage.put(
                        blob_key,
                        destination,
                        content_type=NETWORK_GRAPH_BINARY_CONTENT_TYPE,
                    )
                    published = True
                    result = PublicArtifactBuildResult(
                        transform=transform,
                        sha256=sha256,
                        blob_key=blob_key,
                        published_new=not preexisting,
                    )
                    _check_cancel(cancel_check)
                    if commit_metadata is not None:
                        commit_metadata(result)
                    return result
                except BaseException:
                    if published and not preexisting:
                        try:
                            delete_written_keys(storage, (blob_key,))
                        except BaseException as cleanup_error:
                            raise RuntimeError(
                                "public graph artifact cleanup failed after publish error"
                            ) from cleanup_error
                    raise
    raise AssertionError("public graph artifact build did not publish an artifact")


def _sha256_file(
    file: BinaryIO,
    *,
    progress_callback: Callable[[str, int, int], None] | None = None,
    cancel_check: Callable[[], bool] | None = None,
    stage: str = "hash",
) -> str:
    digest = hashlib.sha256()
    file.seek(0)
    completed = 0
    total = _file_size(file)
    while chunk := file.read(_COPY_CHUNK_BYTES):
        _check_cancel(cancel_check)
        digest.update(chunk)
        completed += len(chunk)
        if progress_callback is not None:
            progress_callback(stage, completed, total)
    return digest.hexdigest()


def _file_size(file: BinaryIO) -> int:
    position = file.tell()
    file.seek(0, 2)
    size = file.tell()
    file.seek(position)
    return size


def _check_cancel(cancel_check: Callable[[], bool] | None) -> None:
    if cancel_check is not None and cancel_check():
        raise PublicBinaryTransformCancelled("public graph artifact build cancelled")


__all__ = [
    "PublicArtifactBuildResult",
    "PublicGraphUnavailableError",
    "PublicNodeCodec",
    "build_public_graph_artifact",
    "public_graph_header",
    "transform_public_graph_artifact",
]
