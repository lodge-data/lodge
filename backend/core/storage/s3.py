"""S3 ``StorageProvider`` — read-only access to an Amazon S3 bucket.

Mirrors the shape of ``GoogleDriveStorageProvider`` and
``OneDriveStorageProvider`` so the worker's external-state ingestion
loop treats S3 the same as any other file source. boto3 is fully
synchronous, so async entry points wrap blocking calls with
``asyncio.to_thread`` exactly like the Drive provider.

Read-only by design: ``write_file`` and ``delete_file`` raise
``NotImplementedError``. Operators expecting bidirectional sync
should run a different connector — Lodge's ingestion model is
upstream-pull-only.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any, Optional

from backend.core.storage.base import FileInfo, StorageProvider
from backend.core.storage.object_names import folder_path, guess_mime, has_allowed_extension


class S3ConfigError(RuntimeError):
    """Raised when S3 credentials or bucket configuration is invalid."""


class S3StorageProvider(StorageProvider):
    """Read-only S3 storage provider.

    Hands every blocking boto3 call to a worker thread via
    ``asyncio.to_thread`` so the event loop stays responsive during
    long ``list_objects_v2`` paginations.
    """

    def __init__(
        self,
        credentials: dict[str, Any],
        bucket: str,
        region: str,
        prefix: Optional[str] = None,
    ) -> None:
        access_key = (credentials.get("access_key_id") or "").strip()
        secret_key = (credentials.get("secret_access_key") or "").strip()
        if not access_key or not secret_key:
            raise S3ConfigError(
                "S3 credentials missing — both access_key_id and secret_access_key are required."
            )
        if not bucket:
            raise S3ConfigError("S3 bucket name is required.")
        if not region:
            raise S3ConfigError("S3 region is required.")
        self._access_key = access_key
        self._secret_key = secret_key
        self._bucket = bucket
        self._region = region
        # Prefix is normalized to never start with ``/`` (S3 keys are
        # naked relative paths) and to keep an explicit trailing
        # ``/`` only if the operator provided one — that way we can
        # distinguish "everything under ``data/``" from "the single
        # key ``data``".
        self._prefix = (prefix or "").lstrip("/")
        self._client: Any = None  # lazily created in worker thread
        # Guards the lazy ``_client`` init under concurrent awaits.
        # Without this, two coroutines that both ``await
        # provider.list_files()`` from a ``gather`` could each see
        # ``self._client is None``, both dispatch ``to_thread``, and
        # leak the first client's connection pool when the second
        # assignment lands.
        self._client_lock: asyncio.Lock = asyncio.Lock()

    # ------------------------------------------------------------------
    # boto3 client lifecycle
    # ------------------------------------------------------------------

    def _build_client(self) -> Any:
        """Construct a boto3 S3 client. Called inside ``asyncio.to_thread``
        so its blocking import happens off the event loop."""
        # Imported lazily so the scheduler doesn't pay the boto3
        # startup cost when no S3 connector is configured.
        import boto3

        return boto3.client(
            "s3",
            aws_access_key_id=self._access_key,
            aws_secret_access_key=self._secret_key,
            region_name=self._region,
        )

    async def _client_in_thread(self) -> Any:
        # Lock guards the check-then-act so concurrent awaits don't
        # construct duplicate clients. Lock is only contended on the
        # very first call per provider; subsequent calls take it,
        # find ``self._client`` populated, and return immediately.
        async with self._client_lock:
            if self._client is None:
                self._client = await asyncio.to_thread(self._build_client)
        return self._client

    def build_client_sync(self) -> Any:
        """Synchronous client construction for callers that don't have
        an event loop available — currently the ``Source.check_connection``
        path, which is invoked from the admin "Test connection" button
        outside the worker's async context.
        """
        return self._build_client()

    # ------------------------------------------------------------------
    # StorageProvider implementation
    # ------------------------------------------------------------------

    async def list_files(
        self,
        prefix: str = "",
        extensions: Optional[list[str]] = None,
    ) -> list[FileInfo]:
        client = await self._client_in_thread()
        effective_prefix = self._effective_prefix(prefix)
        return await asyncio.to_thread(self._list_files_sync, client, effective_prefix, extensions)

    async def read_file(self, path: str) -> bytes:
        client = await self._client_in_thread()
        return await asyncio.to_thread(self._read_file_sync, client, path)

    async def write_file(self, path: str, data: bytes) -> FileInfo:
        raise NotImplementedError("S3 connector is read-only; write_file is not supported.")

    async def delete_file(self, path: str) -> bool:
        raise NotImplementedError("S3 connector is read-only; delete_file is not supported.")

    async def list_changes_since(
        self,
        since: datetime,
        prefix: str = "",
    ) -> list[FileInfo]:
        # S3's ListObjectsV2 has no server-side timestamp filter;
        # we list everything under the prefix and filter client-side.
        # Same approach Drive's connector uses for un-filtered queries.
        all_files = await self.list_files(prefix=prefix)
        return [f for f in all_files if f.modified_at > since]

    # ------------------------------------------------------------------
    # Synchronous helpers (run in worker threads)
    # ------------------------------------------------------------------

    def _list_files_sync(
        self,
        client: Any,
        effective_prefix: str,
        extensions: Optional[list[str]],
    ) -> list[FileInfo]:
        paginator = client.get_paginator("list_objects_v2")
        page_iter = paginator.paginate(Bucket=self._bucket, Prefix=effective_prefix)
        files: list[FileInfo] = []
        for page in page_iter:
            for obj in page.get("Contents", []) or []:
                if _is_zero_byte_directory_marker(obj):
                    continue
                if extensions and not has_allowed_extension(obj["Key"], extensions):
                    continue
                files.append(self._object_to_file_info(obj))
        return files

    def _read_file_sync(self, client: Any, path: str) -> bytes:
        response = client.get_object(Bucket=self._bucket, Key=path)
        body = response["Body"]
        try:
            return body.read()
        finally:
            body.close()

    # ------------------------------------------------------------------
    # FileInfo construction
    # ------------------------------------------------------------------

    def _object_to_file_info(self, obj: dict[str, Any]) -> FileInfo:
        """Translate a boto3 ListObjectsV2 entry into Lodge's FileInfo.

        ``path`` is the S3 key (acts as the dedup primary key);
        ``content_hash`` reads the ETag stripped of quotes — for
        non-multipart uploads this is the MD5 of the object, which
        Lodge's media handler can use to register without re-download.
        Multipart uploads have a non-MD5 ETag; clients that need
        true content hashes should compute them downstream.
        """
        key = obj["Key"]
        last_modified = obj["LastModified"]
        if last_modified.tzinfo is None:
            last_modified = last_modified.replace(tzinfo=timezone.utc)
        etag = (obj.get("ETag") or "").strip('"') or None
        return FileInfo(
            path=key,
            name=key.rsplit("/", 1)[-1],
            size=int(obj.get("Size", 0)),
            modified_at=last_modified,
            mime_type=guess_mime(key),
            content_hash=etag,
            folder_path=folder_path(key),
            provider_ancestry=[],
        )

    def _effective_prefix(self, runtime_prefix: str) -> str:
        """Combine the configured base prefix with a runtime override.

        ``list_files(prefix=...)`` lets the stream constrain reads to
        a subtree on the fly (e.g. for change tracking inside a
        subfolder). When both are set we concatenate; when neither
        is set we list the whole bucket.
        """
        runtime_prefix = (runtime_prefix or "").lstrip("/")
        if self._prefix and runtime_prefix:
            base = self._prefix.rstrip("/")
            return f"{base}/{runtime_prefix}"
        return runtime_prefix or self._prefix


# ----------------------------------------------------------------------
# Module-level helpers
# ----------------------------------------------------------------------


def _is_zero_byte_directory_marker(obj: dict[str, Any]) -> bool:
    """Skip the zero-byte placeholder objects S3 console creates when
    an operator clicks "Create folder". They look like real keys to
    list_objects_v2 but represent no actual content."""
    return obj.get("Size", 0) == 0 and obj["Key"].endswith("/")


__all__ = ["S3StorageProvider", "S3ConfigError"]
