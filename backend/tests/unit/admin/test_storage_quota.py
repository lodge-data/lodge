from __future__ import annotations

import io

import pytest

from backend.modules.object_storage.base import StorageUsage
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.object_storage.quota import StorageQuotaBackend, StorageQuotaExceededError

pytestmark = pytest.mark.unit


def test_storage_quota_blocks_put_over_limit(tmp_path) -> None:
    backend = StorageQuotaBackend(LocalFilesystemBackend(tmp_path), max_bytes=4)
    backend.put("small.txt", b"1234")

    with pytest.raises(StorageQuotaExceededError):
        backend.put("too-big.txt", b"5")


def test_storage_quota_allows_overwrite_without_double_counting(tmp_path) -> None:
    backend = StorageQuotaBackend(LocalFilesystemBackend(tmp_path), max_bytes=4)
    backend.put("same.txt", b"1234")

    backend.put("same.txt", b"12")

    assert backend.get("same.txt") == b"12"


def test_storage_quota_fails_closed_on_truncated_usage(tmp_path) -> None:
    class TruncatedUsageBackend(LocalFilesystemBackend):
        def usage(self, *, complete: bool = False) -> StorageUsage:
            return StorageUsage(
                backend_type="local",
                total_bytes=0,
                object_count=0,
                truncated=True,
            )

    backend = StorageQuotaBackend(TruncatedUsageBackend(tmp_path), max_bytes=4)

    with pytest.raises(StorageQuotaExceededError):
        backend.put("file.txt", b"1")


def test_storage_quota_spools_nonseekable_stream_without_read_all(tmp_path) -> None:
    class NonSeekable:
        def __init__(self) -> None:
            self._source = io.BytesIO(b"1234")

        def read(self, size: int = -1) -> bytes:
            assert size > 0
            return self._source.read(size)

    backend = StorageQuotaBackend(LocalFilesystemBackend(tmp_path), max_bytes=4)
    backend.put("stream.txt", NonSeekable())  # type: ignore[arg-type]
    assert backend.get("stream.txt") == b"1234"
