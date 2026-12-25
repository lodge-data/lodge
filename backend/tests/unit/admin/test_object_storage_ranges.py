"""Exact byte ranges preserve backend bounds, tenant scoping and ciphertext safety."""

import io
import uuid
from unittest.mock import MagicMock

import pytest
from cryptography.fernet import Fernet

from backend.core.middleware.tenant_context import tenant_scope
from backend.modules.object_storage import (
    EncryptingBackend,
    FernetCipher,
    LocalFilesystemBackend,
    ObjectStorageError,
)
from backend.modules.object_storage.quota import ResourceStorageQuotaBackend, StorageQuotaBackend
from backend.modules.object_storage.s3 import S3Backend
from backend.modules.object_storage.tenant_scoped import TenantScopedBackend
from backend.tests.unit.admin.test_azure_object_storage import _backend


def test_local_ranges_scope_and_unsupported_encryption(tmp_path):
    local = LocalFilesystemBackend(tmp_path)
    backend = TenantScopedBackend(
        ResourceStorageQuotaBackend(StorageQuotaBackend(local, max_bytes=100), tenant_scoped=True)
    )
    tenant = uuid.uuid4()
    with tenant_scope(tenant):
        TenantScopedBackend(local).put("file", b"0123456789")
        out = io.BytesIO()
        assert backend.download_range_to("file", out, offset=3, length=4) == 4
        assert out.getvalue() == b"3456"
        with pytest.raises(ObjectStorageError):
            backend.download_range_to("file", io.BytesIO(), offset=8, length=4)
        with pytest.raises(ValueError):
            backend.download_range_to("../file", io.BytesIO(), offset=0, length=1)
    with tenant_scope(uuid.uuid4()), pytest.raises(ObjectStorageError):
        backend.download_range_to("file", io.BytesIO(), offset=0, length=1)
    encrypted = EncryptingBackend(
        LocalFilesystemBackend(tmp_path), FernetCipher(Fernet.generate_key().decode())
    )
    encrypted.put("encrypted", b"private data")
    with pytest.raises(NotImplementedError):
        encrypted.download_range_to("encrypted", io.BytesIO(), offset=0, length=4)


@pytest.mark.parametrize("offset,length", [(-1, 1), (0, 0), (0, -1), (True, 1), (0, False)])
def test_invalid_ranges_fail_before_provider_access(tmp_path, offset, length):
    with pytest.raises(ValueError):
        LocalFilesystemBackend(tmp_path).download_range_to(
            "missing", io.BytesIO(), offset=offset, length=length
        )


def test_azure_range_uses_sdk_bounds_and_rejects_short_body():
    backend, _, container = _backend()
    blob = container.get_blob_client.return_value
    blob.download_blob.return_value.chunks.return_value = [b"ab", b"cd"]
    out = io.BytesIO()
    assert backend.download_range_to("file", out, offset=10, length=4) == 4
    assert out.getvalue() == b"abcd"
    blob.download_blob.assert_called_once_with(
        offset=10, length=4, timeout=30, connection_timeout=30, read_timeout=30
    )
    blob.download_blob.return_value.chunks.return_value = [b"ab"]
    with pytest.raises(ObjectStorageError, match="incomplete"):
        backend.download_range_to("file", io.BytesIO(), offset=10, length=4)


@pytest.mark.parametrize(
    "content_range,chunks,error",
    [
        ("bytes 10-13/20", [b"ab", b"cd"], None),
        (None, [b"whole object"], "honor"),
        ("bytes 10-13/20", [b"ab"], "incomplete"),
        ("bytes 10-13/20", [b"abcde"], "more"),
    ],
)
def test_s3_range_is_exact_and_closes_body(content_range, chunks, error):
    backend = object.__new__(S3Backend)
    backend._bucket = "objects"
    backend._client_error_cls = RuntimeError
    backend._client = MagicMock()
    body = MagicMock()
    body.iter_chunks.return_value = chunks
    backend._client.get_object.return_value = {"Body": body, "ContentRange": content_range}
    out = io.BytesIO()
    if error:
        with pytest.raises(ObjectStorageError, match=error):
            backend.download_range_to("file", out, offset=10, length=4)
    else:
        assert backend.download_range_to("file", out, offset=10, length=4) == 4
        assert out.getvalue() == b"abcd"
    backend._client.get_object.assert_called_once_with(
        Bucket="objects", Key="file", Range="bytes=10-13"
    )
    body.close.assert_called_once()
