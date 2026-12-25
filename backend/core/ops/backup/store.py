"""Storage backends for pg_dump snapshot backups."""

from __future__ import annotations

import base64
import builtins
import functools
import io
import json
import logging
import os
import re
import shutil
import tempfile
import time
import uuid
from collections import deque
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import IO, Any, Callable, Iterator

from backend.config import settings

logger = logging.getLogger(__name__)

BACKUP_SUFFIX = ".dump"
#: In-progress dumps are written under this suffix and renamed to the final
#: name only once complete, so a killed process never leaves a plausible
#: looking file behind.
PARTIAL_SUFFIX = ".partial"
#: Sidecar written next to a finished dump (``<name>.dump.complete``). A local
#: dump counts as complete only while this marker exists and its recorded size
#: matches the file on disk.
COMPLETE_SUFFIX = ".complete"
DownloadProgressCallback = Callable[[int, int | None], None]
#: Chunk size for streaming a backup out of a store (downloads, verification).
STREAM_CHUNK_BYTES = 8 * 1024 * 1024


class BackupStorageError(OSError):
    """Raised when configured snapshot backup storage is unavailable."""


@dataclass(frozen=True)
class BackupInfo:
    """Metadata for a single snapshot backup object."""

    filename: str
    size_bytes: int
    created_at: datetime


class BackupStore:
    """Abstract storage surface for pg_dump snapshot backup files."""

    def list(self) -> list[BackupInfo]:
        raise NotImplementedError

    def delete(self, filename: str) -> None:
        raise NotImplementedError

    def list_complete(self) -> builtins.list[BackupInfo]:
        """Backups known to be whole, newest first.

        Object stores publish an object only after the upload finishes, so
        everything they list is complete. The local store overrides this.
        """
        return self.list()

    def save_bytes(self, filename: str, contents: bytes) -> BackupInfo:
        raise NotImplementedError

    def save_file(self, filename: str, path: Path) -> BackupInfo:
        raise NotImplementedError

    def read_bytes(self, filename: str) -> bytes:
        raise NotImplementedError

    def open_stream(self, filename: str) -> Iterator[bytes]:
        """Return the backup's bytes as an iterator of chunks.

        A missing backup raises ``FileNotFoundError`` from this call, before
        any chunk is produced, so callers can map it to a 404 before they
        start streaming a response.
        """
        raise NotImplementedError

    @contextmanager
    def local_path(
        self,
        filename: str,
        progress_callback: DownloadProgressCallback | None = None,
    ) -> Iterator[Path]:
        raise NotImplementedError


class LocalBackupStore(BackupStore):
    def __init__(self, backup_dir: str) -> None:
        self._backup_dir = Path(backup_dir)

    def directory(self) -> Path:
        try:
            self._backup_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise BackupStorageError(str(exc)) from exc
        return self._backup_dir

    def path_for(self, filename: str) -> Path:
        path = self.directory() / filename
        if not path.exists():
            raise FileNotFoundError(f"Backup not found: {filename}")
        return path

    def list(self) -> list[BackupInfo]:
        entries: list[BackupInfo] = []
        try:
            for path in self.directory().iterdir():
                if not path.is_file() or not path.name.endswith(BACKUP_SUFFIX):
                    continue
                stat = path.stat()
                entries.append(
                    BackupInfo(
                        filename=path.name,
                        size_bytes=stat.st_size,
                        created_at=datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc),
                    )
                )
        except OSError as exc:
            raise BackupStorageError(str(exc)) from exc
        entries.sort(key=lambda entry: entry.created_at, reverse=True)
        return entries

    def partial_path_for(self, filename: str) -> Path:
        """Where an in-progress dump for ``filename`` is written."""
        return self.directory() / f"{filename}{PARTIAL_SUFFIX}"

    def _marker_path(self, filename: str) -> Path:
        return self.directory() / f"{filename}{COMPLETE_SUFFIX}"

    def mark_complete(self, filename: str, size_bytes: int) -> None:
        """Record that ``filename`` is a whole dump of ``size_bytes`` bytes.

        Written atomically (temp file, fsync, rename) so a crash never leaves a
        half-written marker that parses as valid.
        """
        marker = self._marker_path(filename)
        tmp = marker.with_name(marker.name + ".tmp")
        payload = json.dumps(
            {
                "filename": filename,
                "size_bytes": size_bytes,
                "completed_at": datetime.now(timezone.utc).isoformat(),
            }
        )
        try:
            with open(tmp, "w", encoding="utf-8") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp, marker)
        except OSError as exc:
            tmp.unlink(missing_ok=True)
            raise BackupStorageError(str(exc)) from exc

    def is_complete(self, filename: str) -> bool:
        """True when a marker exists and its size matches the file on disk."""
        try:
            recorded = json.loads(self._marker_path(filename).read_text(encoding="utf-8"))
            actual = (self.directory() / filename).stat().st_size
        except (OSError, ValueError):
            return False
        return isinstance(recorded, dict) and recorded.get("size_bytes") == actual

    def list_complete(self) -> builtins.list[BackupInfo]:
        return [entry for entry in self.list() if self.is_complete(entry.filename)]

    def sweep_partials(self, min_age_seconds: float) -> builtins.list[str]:
        """Delete abandoned ``*.partial`` files and orphaned markers.

        Only entries not modified for ``min_age_seconds`` are removed. A dump
        that is still being written keeps updating its mtime and ``pg_dump`` is
        killed at ``backup_timeout_seconds``, so passing that timeout makes an
        untouched ``.partial`` provably dead, while a concurrent manual backup
        is left alone. Returns the removed filenames.
        """
        cutoff = time.time() - min_age_seconds
        directory = self.directory()
        removed: list[str] = []
        try:
            for path in directory.iterdir():
                name = path.name
                if not path.is_file():
                    continue
                is_partial = name.endswith(PARTIAL_SUFFIX)
                is_orphan_marker = name.endswith(COMPLETE_SUFFIX + ".tmp") or (
                    name.endswith(COMPLETE_SUFFIX)
                    and not (directory / name.removesuffix(COMPLETE_SUFFIX)).exists()
                )
                if not (is_partial or is_orphan_marker):
                    continue
                try:
                    if path.stat().st_mtime > cutoff:
                        continue
                    path.unlink()
                except FileNotFoundError:
                    continue
                except OSError:
                    logger.exception("Could not remove stale backup leftover %s", name)
                    continue
                removed.append(name)
        except OSError as exc:
            raise BackupStorageError(str(exc)) from exc
        return removed

    def delete(self, filename: str) -> None:
        try:
            self.path_for(filename).unlink()
            self._marker_path(filename).unlink(missing_ok=True)
        except FileNotFoundError:
            raise
        except OSError as exc:
            raise BackupStorageError(str(exc)) from exc

    def _publish(self, filename: str, partial: Path) -> BackupInfo:
        """Move a fully written ``partial`` to ``filename`` and mark it complete.

        The marker goes first: a crash between the two steps leaves a marker
        with no dump (swept as an orphan) and the partial (swept as stale),
        never an unmarked-but-final file.
        """
        destination = self.directory() / filename
        try:
            size = partial.stat().st_size
            self.mark_complete(filename, size)
            os.replace(partial, destination)
            stat = destination.stat()
        except OSError as exc:
            partial.unlink(missing_ok=True)
            self._marker_path(filename).unlink(missing_ok=True)
            raise BackupStorageError(str(exc)) from exc
        return BackupInfo(
            filename=filename,
            size_bytes=stat.st_size,
            created_at=datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc),
        )

    def publish_partial(self, filename: str) -> BackupInfo:
        """Promote the finished ``<filename>.partial`` written by ``pg_dump``."""
        return self._publish(filename, self.partial_path_for(filename))

    def save_bytes(self, filename: str, contents: bytes) -> BackupInfo:
        partial = self.partial_path_for(filename)
        try:
            partial.write_bytes(contents)
        except OSError as exc:
            partial.unlink(missing_ok=True)
            raise BackupStorageError(str(exc)) from exc
        return self._publish(filename, partial)

    def save_file(self, filename: str, path: Path) -> BackupInfo:
        partial = self.partial_path_for(filename)
        try:
            partial.write_bytes(path.read_bytes())
        except OSError as exc:
            partial.unlink(missing_ok=True)
            raise BackupStorageError(str(exc)) from exc
        return self._publish(filename, partial)

    def read_bytes(self, filename: str) -> bytes:
        try:
            return self.path_for(filename).read_bytes()
        except OSError as exc:
            raise BackupStorageError(str(exc)) from exc

    def open_stream(self, filename: str) -> Iterator[bytes]:
        return _iter_file_chunks(open(self.path_for(filename), "rb"))

    @contextmanager
    def local_path(
        self,
        filename: str,
        progress_callback: DownloadProgressCallback | None = None,
    ) -> Iterator[Path]:
        path = self.path_for(filename)
        if progress_callback is not None:
            progress_callback(path.stat().st_size, path.stat().st_size)
        yield path


class S3BackupStore(BackupStore):
    def __init__(
        self,
        *,
        bucket: str,
        prefix: str = "",
        region: str = "",
        endpoint_url: str = "",
        access_key_id: str = "",
        secret_access_key: str = "",
        server_side_encryption: str = "",
        kms_key_id: str = "",
    ) -> None:
        try:
            import boto3  # type: ignore[import-not-found]
            from botocore.exceptions import ClientError  # type: ignore[import-not-found]
        except ImportError as exc:
            raise BackupStorageError("boto3 is required for S3 snapshot backup storage.") from exc
        if not bucket:
            raise BackupStorageError("LODGE_BACKUP_S3_BUCKET is required for S3 backups.")

        self._client_error_cls = ClientError
        self._bucket = bucket
        self._prefix = _clean_prefix(prefix)
        self._server_side_encryption = server_side_encryption.strip()
        self._kms_key_id = kms_key_id.strip()
        self._client = boto3.client(
            "s3",
            region_name=region or None,
            endpoint_url=endpoint_url or None,
            aws_access_key_id=access_key_id or None,
            aws_secret_access_key=secret_access_key or None,
        )

    def _key(self, filename: str) -> str:
        return f"{self._prefix}/{filename}" if self._prefix else filename

    def _filename_from_key(self, key: str) -> str | None:
        if self._prefix:
            prefix = f"{self._prefix}/"
            if not key.startswith(prefix):
                return None
            filename = key.removeprefix(prefix)
        else:
            filename = key
        if "/" in filename or not filename.endswith(BACKUP_SUFFIX):
            return None
        return filename

    def _extra_args(self) -> dict[str, str]:
        extra: dict[str, str] = {}
        if self._server_side_encryption:
            extra["ServerSideEncryption"] = self._server_side_encryption
        if self._kms_key_id:
            extra["SSEKMSKeyId"] = self._kms_key_id
        return extra

    def list(self) -> list[BackupInfo]:
        entries: list[BackupInfo] = []
        try:
            paginator = self._client.get_paginator("list_objects_v2")
            for page in paginator.paginate(Bucket=self._bucket, Prefix=self._prefix):
                for obj in page.get("Contents") or ():
                    filename = self._filename_from_key(obj.get("Key", ""))
                    if filename is None:
                        continue
                    last_modified = obj.get("LastModified")
                    if last_modified is None:
                        created_at = datetime.now(timezone.utc)
                    else:
                        created_at = last_modified
                        if created_at.tzinfo is None:
                            created_at = created_at.replace(tzinfo=timezone.utc)
                    entries.append(
                        BackupInfo(
                            filename=filename,
                            size_bytes=int(obj.get("Size", 0)),
                            created_at=created_at,
                        )
                    )
        except self._client_error_cls as exc:
            raise BackupStorageError(f"S3 list failed: {_s3_error_code(exc)}") from exc
        entries.sort(key=lambda entry: entry.created_at, reverse=True)
        return entries

    def delete(self, filename: str) -> None:
        try:
            if not self._exists(filename):
                raise FileNotFoundError(f"Backup not found: {filename}")
            self._client.delete_object(Bucket=self._bucket, Key=self._key(filename))
        except self._client_error_cls as exc:
            raise BackupStorageError(f"S3 delete failed: {_s3_error_code(exc)}") from exc

    def save_bytes(self, filename: str, contents: bytes) -> BackupInfo:
        with tempfile.NamedTemporaryFile(suffix=BACKUP_SUFFIX) as tmp:
            tmp.write(contents)
            tmp.flush()
            return self.save_file(filename, Path(tmp.name))

    def save_file(self, filename: str, path: Path) -> BackupInfo:
        key = self._key(filename)
        try:
            extra_args = self._extra_args()
            kwargs: dict[str, Any] = {
                "Filename": str(path),
                "Bucket": self._bucket,
                "Key": key,
            }
            if extra_args:
                kwargs["ExtraArgs"] = extra_args
            self._client.upload_file(**kwargs)
            head = self._client.head_object(Bucket=self._bucket, Key=key)
        except self._client_error_cls as exc:
            raise BackupStorageError(f"S3 upload failed: {_s3_error_code(exc)}") from exc
        last_modified = head.get("LastModified")
        created_at = last_modified if last_modified is not None else datetime.now(timezone.utc)
        if created_at.tzinfo is None:
            created_at = created_at.replace(tzinfo=timezone.utc)
        return BackupInfo(
            filename=filename,
            size_bytes=int(head.get("ContentLength", path.stat().st_size)),
            created_at=created_at,
        )

    def read_bytes(self, filename: str) -> bytes:
        try:
            response = self._client.get_object(Bucket=self._bucket, Key=self._key(filename))
        except self._client_error_cls as exc:
            if _s3_is_not_found(exc):
                raise FileNotFoundError(f"Backup not found: {filename}") from exc
            raise BackupStorageError(f"S3 download failed: {_s3_error_code(exc)}") from exc
        return response["Body"].read()

    def open_stream(self, filename: str) -> Iterator[bytes]:
        try:
            response = self._client.get_object(Bucket=self._bucket, Key=self._key(filename))
        except self._client_error_cls as exc:
            if _s3_is_not_found(exc):
                raise FileNotFoundError(f"Backup not found: {filename}") from exc
            raise BackupStorageError(f"S3 download failed: {_s3_error_code(exc)}") from exc
        return iter(response["Body"].iter_chunks(chunk_size=STREAM_CHUNK_BYTES))

    @contextmanager
    def local_path(
        self,
        filename: str,
        progress_callback: DownloadProgressCallback | None = None,
    ) -> Iterator[Path]:
        with tempfile.NamedTemporaryFile(suffix=BACKUP_SUFFIX) as tmp:
            path = Path(tmp.name)
            total_bytes: int | None = None
            downloaded_bytes = 0
            try:
                try:
                    head = self._client.head_object(Bucket=self._bucket, Key=self._key(filename))
                    total_bytes = int(head.get("ContentLength", 0)) or None
                except self._client_error_cls:
                    total_bytes = None

                def _on_progress(bytes_amount: int) -> None:
                    nonlocal downloaded_bytes
                    downloaded_bytes += int(bytes_amount)
                    if progress_callback is not None:
                        progress_callback(downloaded_bytes, total_bytes)

                self._client.download_file(
                    Bucket=self._bucket,
                    Key=self._key(filename),
                    Filename=str(path),
                    Callback=_on_progress if progress_callback is not None else None,
                )
            except self._client_error_cls as exc:
                if _s3_is_not_found(exc):
                    raise FileNotFoundError(f"Backup not found: {filename}") from exc
                raise BackupStorageError(f"S3 download failed: {_s3_error_code(exc)}") from exc
            if progress_callback is not None:
                progress_callback(path.stat().st_size, total_bytes or path.stat().st_size)
            yield path

    def _exists(self, filename: str) -> bool:
        try:
            self._client.head_object(Bucket=self._bucket, Key=self._key(filename))
        except self._client_error_cls as exc:
            if _s3_is_not_found(exc):
                return False
            raise BackupStorageError(f"S3 head failed: {_s3_error_code(exc)}") from exc
        return True


#: Size of each block staged while streaming a dump to Azure. A 30 GB dump is
#: about 480 blocks, far below the 50,000-block limit of one block blob, and
#: one block is the only part of the dump held in memory.
AZURE_BLOCK_BYTES = 64 * 1024 * 1024
#: Blob metadata written atomically with the block-list commit. An Azure dump
#: counts as complete only while both keys are present and ``size_bytes``
#: equals the blob's committed length, mirroring the local marker file.
AZURE_COMPLETE_METADATA = "lodge_complete"
AZURE_SIZE_METADATA = "size_bytes"
#: Per-request timeout for Azure calls. The SDK retries transient failures.
_AZURE_REQUEST_TIMEOUT_SECONDS = 300
#: Free space left over after copying a dump to local disk, so a restore or
#: verification never fills the disk the server runs on.
DOWNLOAD_HEADROOM_BYTES = 1024 * 1024 * 1024
#: Blocks uploaded concurrently while the next one is read from pg_dump, so
#: the dump is not paused for every upload. Bounds memory to
#: (concurrency + 1) blocks.
_AZURE_UPLOAD_CONCURRENCY = 2
_AZURE_CONTAINER_NAME = re.compile(r"^(?!.*--)[a-z0-9][a-z0-9-]{1,61}[a-z0-9]$")


class AzureBackupStore(BackupStore):
    """Snapshot backups as block blobs in one dedicated Azure container.

    Authenticates with ``DefaultAzureCredential``, the same mechanism as the
    Azure object-storage backend: the VM's managed identity in production and
    ``az login`` on a developer machine. No storage key or SAS is configured.

    A dump is uploaded as staged blocks and becomes a blob only when the block
    list is committed, which happens after the producer reports success.
    Uncommitted blocks from a failed or killed run never form a blob and Azure
    discards them after seven days. Every blob is written at the Hot tier.
    """

    def __init__(
        self,
        *,
        account_url: str,
        container: str,
        container_client: Any | None = None,
    ) -> None:
        try:
            from azure.core.exceptions import AzureError, ResourceNotFoundError
            from azure.identity import DefaultAzureCredential
            from azure.storage.blob import BlobServiceClient
        except ImportError as exc:
            raise BackupStorageError(
                "azure-identity and azure-storage-blob are required for Azure snapshot backups."
            ) from exc
        account_url = _validate_azure_account_url(account_url)
        container = (container or "").strip()
        if not _AZURE_CONTAINER_NAME.match(container):
            raise BackupStorageError(
                "LODGE_BACKUP_AZURE_CONTAINER must be a valid Azure container name "
                "(3-63 lowercase letters, digits, and single hyphens)."
            )
        self._azure_error_cls = AzureError
        self._not_found_cls = ResourceNotFoundError
        if container_client is None:
            service = BlobServiceClient(
                account_url=account_url,
                credential=DefaultAzureCredential(exclude_interactive_browser_credential=True),
                connection_timeout=_AZURE_REQUEST_TIMEOUT_SECONDS,
                read_timeout=_AZURE_REQUEST_TIMEOUT_SECONDS,
            )
            container_client = service.get_container_client(container)
        self._container = container_client

    def _storage_error(self, action: str, exc: Exception) -> BackupStorageError:
        return BackupStorageError(f"Azure {action} failed: {_azure_error_code(exc)}")

    def _entries(self) -> list[tuple[BackupInfo, bool]]:
        entries: list[tuple[BackupInfo, bool]] = []
        try:
            for blob in self._container.list_blobs(include=["metadata"]):
                name = blob.name
                if "/" in name or not name.endswith(BACKUP_SUFFIX):
                    continue
                size = int(blob.size or 0)
                info = BackupInfo(filename=name, size_bytes=size, created_at=_blob_time(blob))
                entries.append((info, _azure_metadata_complete(blob.metadata, size)))
        except self._azure_error_cls as exc:
            raise self._storage_error("list", exc) from exc
        entries.sort(key=lambda entry: entry[0].created_at, reverse=True)
        return entries

    def list(self) -> list[BackupInfo]:
        return [info for info, _complete in self._entries()]

    def list_complete(self) -> builtins.list[BackupInfo]:
        return [info for info, complete in self._entries() if complete]

    def delete(self, filename: str) -> None:
        try:
            self._container.get_blob_client(filename).delete_blob(
                delete_snapshots="include",
                timeout=_AZURE_REQUEST_TIMEOUT_SECONDS,
            )
        except self._not_found_cls as exc:
            raise FileNotFoundError(f"Backup not found: {filename}") from exc
        except self._azure_error_cls as exc:
            raise self._storage_error("delete", exc) from exc

    def save_stream(
        self,
        filename: str,
        stream: IO[bytes],
        *,
        before_commit: Callable[[], None],
    ) -> BackupInfo:
        """Upload ``stream`` as staged blocks; commit only if ``before_commit`` returns.

        ``before_commit`` runs after the stream is exhausted and must raise if
        the data is not a whole dump (for ``pg_dump``: wait for the process
        and raise on a non-zero exit). Anything it raises propagates with no
        blob committed. The completeness metadata is part of the commit
        itself, so there is no moment at which the blob exists unmarked.
        """
        from azure.storage.blob import BlobBlock, ContentSettings, StandardBlobTier

        blob = self._container.get_blob_client(filename)
        upload_id = uuid.uuid4().hex
        block_ids: list[str] = []
        total = 0
        try:
            with ThreadPoolExecutor(max_workers=_AZURE_UPLOAD_CONCURRENCY) as pool:
                in_flight: deque[Future[Any]] = deque()
                while chunk := _read_exactly(stream, AZURE_BLOCK_BYTES):
                    # Block ids must have one length per blob; the per-upload
                    # id keeps a concurrent upload to the same name apart.
                    block_id = base64.b64encode(
                        f"{upload_id}-{len(block_ids):08d}".encode()
                    ).decode()
                    in_flight.append(
                        pool.submit(
                            blob.stage_block,
                            block_id=block_id,
                            data=chunk,
                            length=len(chunk),
                            validate_content=True,
                            timeout=_AZURE_REQUEST_TIMEOUT_SECONDS,
                        )
                    )
                    block_ids.append(block_id)
                    total += len(chunk)
                    if len(in_flight) >= _AZURE_UPLOAD_CONCURRENCY:
                        in_flight.popleft().result()
                for staged in in_flight:
                    staged.result()
            before_commit()
            blob.commit_block_list(
                [BlobBlock(block_id=block_id) for block_id in block_ids],
                content_settings=ContentSettings(content_type="application/octet-stream"),
                metadata={AZURE_COMPLETE_METADATA: "true", AZURE_SIZE_METADATA: str(total)},
                standard_blob_tier=StandardBlobTier.HOT,
                timeout=_AZURE_REQUEST_TIMEOUT_SECONDS,
            )
            props = blob.get_blob_properties(timeout=_AZURE_REQUEST_TIMEOUT_SECONDS)
        except self._azure_error_cls as exc:
            raise self._storage_error("upload", exc) from exc
        size = int(props.size)
        if size != total:
            raise BackupStorageError(
                f"Azure upload of {filename} committed {size} bytes, expected {total}"
            )
        return BackupInfo(filename=filename, size_bytes=size, created_at=_blob_time(props))

    def save_bytes(self, filename: str, contents: bytes) -> BackupInfo:
        return self.save_stream(filename, io.BytesIO(contents), before_commit=_no_check)

    def save_file(self, filename: str, path: Path) -> BackupInfo:
        try:
            handle = open(path, "rb")
        except OSError as exc:
            raise BackupStorageError(str(exc)) from exc
        with handle:
            return self.save_stream(filename, handle, before_commit=_no_check)

    def _download(self, filename: str) -> Any:
        try:
            return self._container.get_blob_client(filename).download_blob(
                timeout=_AZURE_REQUEST_TIMEOUT_SECONDS
            )
        except self._not_found_cls as exc:
            raise FileNotFoundError(f"Backup not found: {filename}") from exc
        except self._azure_error_cls as exc:
            raise self._storage_error("download", exc) from exc

    def read_bytes(self, filename: str) -> bytes:
        downloader = self._download(filename)
        try:
            return downloader.readall()
        except self._azure_error_cls as exc:
            raise self._storage_error("download", exc) from exc

    def open_stream(self, filename: str) -> Iterator[bytes]:
        return self._iter_download(self._download(filename))

    def _iter_download(self, downloader: Any) -> Iterator[bytes]:
        try:
            yield from downloader.chunks()
        except self._azure_error_cls as exc:
            raise self._storage_error("download", exc) from exc

    @contextmanager
    def local_path(
        self,
        filename: str,
        progress_callback: DownloadProgressCallback | None = None,
    ) -> Iterator[Path]:
        """Download the dump to a temporary file, refusing if it would not fit."""
        downloader = self._download(filename)
        total = int(downloader.size)
        directory = tempfile.gettempdir()
        ensure_room_for_download(Path(directory), total, filename)
        with tempfile.NamedTemporaryFile(suffix=BACKUP_SUFFIX, dir=directory) as tmp:
            written = 0
            for chunk in self._iter_download(downloader):
                tmp.write(chunk)
                written += len(chunk)
                if progress_callback is not None:
                    progress_callback(written, total)
            tmp.flush()
            if written != total:
                raise BackupStorageError(
                    f"Azure download of {filename} returned {written} bytes, expected {total}"
                )
            yield Path(tmp.name)


@functools.lru_cache(maxsize=4)
def _azure_backup_store(account_url: str, container: str) -> AzureBackupStore:
    """One store (and credential, with its token cache) per configuration."""
    return AzureBackupStore(account_url=account_url, container=container)


def get_backup_store() -> BackupStore:
    backend = settings.backup_store.strip().lower()
    if backend == "local":
        return LocalBackupStore(settings.backup_dir)
    if backend == "s3":
        return S3BackupStore(
            bucket=settings.backup_s3_bucket,
            prefix=settings.backup_s3_prefix,
            region=settings.backup_s3_region,
            endpoint_url=settings.backup_s3_endpoint_url,
            access_key_id=settings.backup_s3_access_key_id,
            secret_access_key=settings.backup_s3_secret_access_key,
            server_side_encryption=settings.backup_s3_server_side_encryption,
            kms_key_id=settings.backup_s3_kms_key_id,
        )
    if backend == "azure":
        return _azure_backup_store(
            settings.backup_azure_account_url.strip(),
            settings.backup_azure_container.strip(),
        )
    raise BackupStorageError("LODGE_BACKUP_STORE must be 'local', 's3', or 'azure'.")


def _clean_prefix(prefix: str) -> str:
    cleaned = prefix.strip().strip("/")
    if ".." in cleaned.split("/"):
        raise BackupStorageError("LODGE_BACKUP_S3_PREFIX must not contain '..'.")
    return cleaned


def _s3_error_code(exc: Exception) -> str:
    response = getattr(exc, "response", None) or {}
    code = response.get("Error", {}).get("Code", "")
    return str(code) or type(exc).__name__


def _s3_is_not_found(exc: Exception) -> bool:
    response = getattr(exc, "response", None) or {}
    code = response.get("Error", {}).get("Code", "")
    status = response.get("ResponseMetadata", {}).get("HTTPStatusCode")
    return code in {"NoSuchKey", "NotFound", "404"} or status == 404


def ensure_room_for_download(directory: Path, size_bytes: int, filename: str) -> None:
    """Raise unless ``directory`` can take ``size_bytes`` plus the headroom."""
    free = shutil.disk_usage(directory).free
    needed = size_bytes + DOWNLOAD_HEADROOM_BYTES
    if free < needed:
        raise BackupStorageError(
            f"Not enough free space in {directory} for {filename}: needs {needed} bytes "
            f"(dump plus {DOWNLOAD_HEADROOM_BYTES} headroom), {free} available"
        )


def _iter_file_chunks(handle: IO[bytes]) -> Iterator[bytes]:
    with handle:
        while chunk := handle.read(STREAM_CHUNK_BYTES):
            yield chunk


def _read_exactly(stream: IO[bytes], size: int) -> bytes:
    """Read ``size`` bytes, fewer only at end of stream (pipes return short reads)."""
    parts: list[bytes] = []
    remaining = size
    while remaining > 0:
        chunk = stream.read(remaining)
        if not chunk:
            break
        parts.append(chunk)
        remaining -= len(chunk)
    return b"".join(parts)


def _no_check() -> None:
    """``before_commit`` for data that is already whole when it is read."""


def _validate_azure_account_url(account_url: str) -> str:
    """Require a bare https Azure Blob endpoint: no SAS token, path, or credentials."""
    from backend.core.storage.azure_blob import AzureBlobConfigError, validated_account_url

    if not (account_url or "").strip():
        raise BackupStorageError(
            "LODGE_BACKUP_AZURE_ACCOUNT_URL is required for Azure backups "
            "(e.g. https://<account>.blob.core.windows.net)."
        )
    try:
        return validated_account_url(account_url)
    except AzureBlobConfigError as exc:
        raise BackupStorageError(
            "LODGE_BACKUP_AZURE_ACCOUNT_URL must be a bare https://<account>.blob.core.windows.net "
            "endpoint with no query string or credentials; Azure backups authenticate with "
            "the workload identity."
        ) from exc


def _azure_metadata_complete(metadata: dict[str, str] | None, size: int) -> bool:
    metadata = metadata or {}
    return metadata.get(AZURE_COMPLETE_METADATA) == "true" and metadata.get(
        AZURE_SIZE_METADATA
    ) == str(size)


def _blob_time(blob: Any) -> datetime:
    created = getattr(blob, "creation_time", None) or getattr(blob, "last_modified", None)
    if created is None:
        return datetime.now(timezone.utc)
    if created.tzinfo is None:
        created = created.replace(tzinfo=timezone.utc)
    return created


def _azure_error_code(exc: Exception) -> str:
    code = getattr(exc, "error_code", None) or getattr(exc, "status_code", None)
    return str(code) if code else type(exc).__name__
