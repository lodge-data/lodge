"""Unit tests for the ObjectStorageBackend.usage() implementations."""

from __future__ import annotations

from pathlib import Path

import pytest
from cryptography.fernet import Fernet

from backend.modules.object_storage import (
    EncryptingBackend,
    FernetCipher,
    LocalFilesystemBackend,
    StorageUsage,
)

pytestmark = pytest.mark.unit


class TestLocalUsage:
    def test_empty_root(self, tmp_path: Path) -> None:
        be = LocalFilesystemBackend(tmp_path)
        usage = be.usage()
        assert usage == StorageUsage(
            backend_type="local",
            total_bytes=0,
            object_count=0,
            reserved_keys_excluded=0,
        )

    def test_sums_user_keys(self, tmp_path: Path) -> None:
        be = LocalFilesystemBackend(tmp_path)
        be.put("a", b"x" * 10)
        be.put("folder/b", b"y" * 25)
        be.put("folder/nested/c", b"z" * 5)
        usage = be.usage()
        assert usage.total_bytes == 40
        assert usage.object_count == 3
        assert usage.reserved_keys_excluded == 0

    def test_excludes_partial_temps(self, tmp_path: Path) -> None:
        # Simulate a crashed put's orphan and a health-probe leftover.
        (tmp_path / ".orphan.abcd.partial").write_bytes(b"never counted")
        (tmp_path / ".health_probe").write_bytes(b"never counted either")
        be = LocalFilesystemBackend(tmp_path)
        be.put("real/a", b"counted")
        usage = be.usage()
        assert usage.total_bytes == len(b"counted")
        assert usage.object_count == 1
        assert usage.reserved_keys_excluded == 2

    def test_missing_root_returns_zero(self, tmp_path: Path) -> None:
        # Use a path that doesn't exist yet — backend is
        # constructed but no writes happened.
        nonexistent = tmp_path / "nope"
        be = LocalFilesystemBackend(nonexistent)
        usage = be.usage()
        assert usage.total_bytes == 0
        assert usage.object_count == 0

    def test_symlinked_subtree_outside_not_counted(self, tmp_path: Path) -> None:
        root = tmp_path / "root"
        root.mkdir()
        outside = tmp_path / "outside"
        outside.mkdir()
        (outside / "leaked-big-file.bin").write_bytes(b"x" * 9999)
        (root / "linkdir").symlink_to(outside, target_is_directory=True)
        be = LocalFilesystemBackend(root)
        be.put("real", b"small")
        usage = be.usage()
        # Only the real key's bytes should count, not the
        # symlinked-outside file.
        assert usage.total_bytes == len(b"small")
        assert usage.object_count == 1


class TestS3UsageCap:
    def test_truncates_at_max_objects(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # Drive the S3 usage path with a mock boto3 client so the
        # test has no dependency on boto3's install state. Build
        # a fake paginator that yields more pages than the cap
        # accepts and verify ``truncated=True`` + count hits
        # exactly the cap.
        import backend.modules.object_storage.s3 as s3_module

        monkeypatch.setattr(s3_module, "_USAGE_MAX_OBJECTS", 5)

        class _Paginator:
            def paginate(self, **_kwargs):
                # 3 pages of 3 keys each = 9 objects, cap = 5.
                for batch in range(3):
                    yield {"Contents": [{"Key": f"k{batch}-{i}", "Size": 100} for i in range(3)]}

        class _Client:
            def get_paginator(self, _name: str):
                return _Paginator()

        backend = s3_module.S3Backend.__new__(s3_module.S3Backend)
        backend._client = _Client()  # type: ignore[attr-defined]
        backend._bucket = "test-bucket"  # type: ignore[attr-defined]
        backend._client_error_cls = type("_E", (Exception,), {})  # type: ignore[attr-defined]

        usage = backend.usage()
        assert usage.truncated is True
        assert usage.object_count == 5
        assert usage.total_bytes == 500


class TestEncryptedUsage:
    def test_delegates_ciphertext_size(self, tmp_path: Path) -> None:
        key = Fernet.generate_key().decode("ascii")
        inner = LocalFilesystemBackend(tmp_path)
        wrapper = EncryptingBackend(inner, FernetCipher(key))
        wrapper.put("k", b"payload-100-bytes-long" + b"x" * 78)
        usage = wrapper.usage()
        # Fernet adds ~73 bytes per object, so ciphertext on disk
        # is bigger than plaintext. Usage should report the
        # ciphertext bytes (what physically occupies the backend),
        # not the plaintext.
        assert usage.total_bytes > 100
        assert usage.object_count == 1
        assert usage.backend_type.endswith("+encrypted")


def _paged_s3(monkeypatch, *, cap: int, pages: int, fail_after: int | None = None):
    import backend.modules.object_storage.s3 as s3_module

    monkeypatch.setattr(s3_module, "_USAGE_MAX_OBJECTS", cap)
    error = type("_E", (Exception,), {})

    class _Paginator:
        def paginate(self, **_kwargs):
            for batch in range(pages):
                if fail_after is not None and batch == fail_after:
                    raise error("listing failed partway")
                yield {"Contents": [{"Key": f"k{batch}-{i}", "Size": 100} for i in range(3)]}

    class _Client:
        def get_paginator(self, _name: str):
            return _Paginator()

    backend = s3_module.S3Backend.__new__(s3_module.S3Backend)
    backend._client = _Client()  # type: ignore[attr-defined]
    backend._bucket = "test-bucket"  # type: ignore[attr-defined]
    backend._client_error_cls = error  # type: ignore[attr-defined]
    return backend


class TestCompleteListing:
    """Authoritative readers list past the display cap; display stays bounded."""

    def test_s3_complete_walks_every_page(self, monkeypatch) -> None:
        backend = _paged_s3(monkeypatch, cap=5, pages=3)

        display = backend.usage_for_prefix("tenants/")
        complete = backend.usage_for_prefix("tenants/", complete=True)

        assert (display.object_count, display.truncated) == (5, True)
        assert (complete.object_count, complete.total_bytes) == (9, 900)
        assert complete.truncated is False
        assert backend.usage(complete=True).object_count == 9

    def test_s3_complete_listing_that_fails_partway_is_incomplete(self, monkeypatch) -> None:
        backend = _paged_s3(monkeypatch, cap=5, pages=3, fail_after=2)

        assert backend.usage_for_prefix("", complete=True).truncated is True

    def test_local_accepts_complete(self, tmp_path: Path) -> None:
        backend = LocalFilesystemBackend(tmp_path)
        backend.put("tenants/a/k", b"12345")

        assert backend.usage(complete=True).object_count == 1
        assert backend.usage_for_prefix("tenants/", complete=True).total_bytes == 5

    def test_wrappers_pass_complete_through(self, tmp_path: Path) -> None:
        import uuid
        from unittest.mock import MagicMock

        from backend.core.middleware.tenant_context import tenant_scope
        from backend.modules.object_storage.quota import (
            ResourceStorageQuotaBackend,
            StorageQuotaBackend,
        )
        from backend.modules.object_storage.tenant_scoped import TenantScopedBackend
        from backend.modules.object_storage.usage import tenant_storage_usage

        sample = StorageUsage(backend_type="spy", total_bytes=1, object_count=1)
        tenant_id = uuid.uuid4()
        key = Fernet.generate_key().decode("ascii")
        for build in (
            lambda inner: EncryptingBackend(inner, FernetCipher(key)),
            lambda inner: StorageQuotaBackend(inner, max_bytes=10),
            lambda inner: ResourceStorageQuotaBackend(inner, tenant_scoped=True),
            TenantScopedBackend,
        ):
            inner = MagicMock()
            inner.usage.return_value = sample
            inner.usage_for_prefix.return_value = sample
            wrapper = build(inner)
            with tenant_scope(tenant_id):
                wrapper.usage(complete=True)
                wrapper.usage_for_prefix("tenants/", complete=True)
                wrapper.usage_for_prefix("", complete=True)
                complete_calls = list(inner.usage_for_prefix.call_args_list)
                inner.usage_for_prefix.reset_mock()
                wrapper.usage_for_prefix("")
                display_calls = list(inner.usage_for_prefix.call_args_list)
            inner.usage.assert_called_once_with(complete=True)
            assert complete_calls, build
            assert all(call.kwargs == {"complete": True} for call in complete_calls), build
            assert display_calls, build
            assert all(call.kwargs == {"complete": False} for call in display_calls), build

        inner = MagicMock()
        inner.usage_for_prefix.return_value = sample
        tenant_storage_usage(inner, tenant_id, complete=True)
        assert [call.kwargs for call in inner.usage_for_prefix.call_args_list] == [
            {"complete": True},
            {"complete": True},
        ]
