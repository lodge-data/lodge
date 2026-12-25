"""Unit tests for the native S3 connector.

Mocks boto3 at the client level (the surface ``S3StorageProvider``
actually uses: ``get_paginator``, ``get_object``). Test coverage:
spec/registration, FileInfo translation, prefix scoping, extension
filtering, directory-marker skipping, error categorization for
boto3's ClientError shapes.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from backend.core.connectors.sources import SourceRegistry
from backend.core.connectors.sources.errors import ConnectorErrorKind
from backend.core.connectors.sources.s3 import S3FilesStream, S3Source
from backend.core.storage.s3 import S3ConfigError, S3StorageProvider

pytestmark = pytest.mark.unit


_DEFAULT_CREDS = {
    "access_key_id": "AKIAIOSFODNN7EXAMPLE",
    "secret_access_key": "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
}
_DEFAULT_CONFIG = {"bucket": "research-bucket", "region": "us-east-1"}


def _s3_object(
    key: str,
    size: int = 1024,
    etag: str = "abc123",
    modified: datetime | None = None,
) -> dict[str, Any]:
    return {
        "Key": key,
        "Size": size,
        "ETag": f'"{etag}"',
        "LastModified": modified or datetime(2024, 5, 1, 12, 0, 0, tzinfo=timezone.utc),
    }


def _build_paginator_mock(pages: list[list[dict]]) -> MagicMock:
    """Mock for ``client.get_paginator('list_objects_v2')``.

    Each entry in ``pages`` becomes one page's ``Contents`` list.
    Real boto3 paginators yield a fresh iterator on each
    ``paginate()`` call, so we use ``side_effect`` with a callable
    rather than ``return_value`` with a one-shot iterator.
    """
    paginator = MagicMock(name="Paginator")
    paginator.paginate.side_effect = lambda **_: iter([{"Contents": page} for page in pages])
    return paginator


def _build_client_mock(pages: list[list[dict]]) -> MagicMock:
    client = MagicMock(name="S3Client")
    client.get_paginator.return_value = _build_paginator_mock(pages)
    return client


# ----------------------------------------------------------------------
# Registry + spec
# ----------------------------------------------------------------------


def test_s3_registers_with_registry() -> None:
    cls = SourceRegistry.get("s3")
    assert cls is S3Source


def test_s3_spec_is_static_keys_no_oauth() -> None:
    spec = S3Source.spec()
    assert spec.connector_type == "s3"
    assert spec.display_name == "Amazon S3"
    assert spec.supports_oauth is False
    assert spec.oauth_provider_key is None

    # Bucket and region are required config fields.
    assert "bucket" in spec.config_schema["required"]
    assert "region" in spec.config_schema["required"]
    # prefix is optional.
    assert "prefix" not in spec.config_schema["required"]

    # Both halves of the credentials are required.
    assert spec.credentials_schema["required"] == [
        "access_key_id",
        "secret_access_key",
    ]
    # Secret half is masked; access key id is plain.
    assert spec.credentials_schema["properties"]["secret_access_key"]["x-lodge-secret"] is True
    assert "x-lodge-secret" not in spec.credentials_schema["properties"]["access_key_id"]


# ----------------------------------------------------------------------
# Provider construction guards
# ----------------------------------------------------------------------


def test_provider_rejects_missing_credentials() -> None:
    with pytest.raises(S3ConfigError, match="credentials missing"):
        S3StorageProvider(credentials={}, bucket="b", region="us-east-1")


def test_provider_rejects_missing_bucket() -> None:
    with pytest.raises(S3ConfigError, match="bucket"):
        S3StorageProvider(credentials=_DEFAULT_CREDS, bucket="", region="us-east-1")


def test_provider_rejects_missing_region() -> None:
    with pytest.raises(S3ConfigError, match="region"):
        S3StorageProvider(credentials=_DEFAULT_CREDS, bucket="b", region="")


# ----------------------------------------------------------------------
# list_files — pagination + FileInfo translation
# ----------------------------------------------------------------------


def test_list_files_yields_file_info_per_object() -> None:
    pages = [
        [
            _s3_object("research/2024/paper-1.pdf", size=2048, etag="hash-1"),
            _s3_object("research/2024/notes.txt", size=128, etag="hash-2"),
        ],
        [_s3_object("research/2024/figures/chart.png", size=4096, etag="hash-3")],
    ]
    client = _build_client_mock(pages)
    provider = S3StorageProvider(
        credentials=_DEFAULT_CREDS, bucket="research-bucket", region="us-east-1"
    )
    with patch.object(provider, "_build_client", return_value=client):
        files = asyncio.run(provider.list_files())

    paths = [f.path for f in files]
    assert paths == [
        "research/2024/paper-1.pdf",
        "research/2024/notes.txt",
        "research/2024/figures/chart.png",
    ]
    # ETag becomes content_hash with quotes stripped.
    assert files[0].content_hash == "hash-1"
    # MIME guessed from extension.
    assert files[0].mime_type == "application/pdf"
    assert files[1].mime_type == "text/plain"
    assert files[2].mime_type == "image/png"
    # Folder path matches everything before the final slash.
    assert files[0].folder_path == "research/2024"
    assert files[2].folder_path == "research/2024/figures"
    # Names are the leaf segment.
    assert files[0].name == "paper-1.pdf"


def test_list_files_skips_zero_byte_directory_markers() -> None:
    """S3 console creates 0-byte placeholder objects ending in ``/``
    when an operator clicks "Create folder". They aren't real files
    and must be dropped from list_files output."""
    pages = [
        [
            _s3_object("research/", size=0, etag="folder-marker"),
            _s3_object("research/paper.pdf", size=1024, etag="hash-1"),
        ]
    ]
    client = _build_client_mock(pages)
    provider = S3StorageProvider(credentials=_DEFAULT_CREDS, bucket="b", region="us-east-1")
    with patch.object(provider, "_build_client", return_value=client):
        files = asyncio.run(provider.list_files())

    assert [f.path for f in files] == ["research/paper.pdf"]


def test_list_files_filters_by_extension_case_insensitively() -> None:
    pages = [
        [
            _s3_object("a.PDF", size=1),
            _s3_object("b.txt", size=1),
            _s3_object("c.pdf", size=1),
            _s3_object("d.csv", size=1),
        ]
    ]
    client = _build_client_mock(pages)
    provider = S3StorageProvider(credentials=_DEFAULT_CREDS, bucket="b", region="us-east-1")
    with patch.object(provider, "_build_client", return_value=client):
        files = asyncio.run(provider.list_files(extensions=["pdf"]))

    assert sorted(f.path for f in files) == ["a.PDF", "c.pdf"]


def test_list_files_uses_configured_prefix() -> None:
    """A prefix configured at construction time is sent to boto3 as
    the Prefix parameter — operators can scope an entire connector
    to a subdirectory."""
    pages = [[_s3_object("research/2024/a.pdf")]]
    client = _build_client_mock(pages)
    provider = S3StorageProvider(
        credentials=_DEFAULT_CREDS,
        bucket="b",
        region="us-east-1",
        prefix="research/2024/",
    )
    with patch.object(provider, "_build_client", return_value=client):
        asyncio.run(provider.list_files())

    paginator = client.get_paginator.return_value
    paginator.paginate.assert_called_once_with(Bucket="b", Prefix="research/2024/")


def test_list_files_combines_construction_and_runtime_prefixes() -> None:
    """When both a configured prefix and a runtime prefix are set,
    the runtime prefix nests under the configured one (so a single
    connector can drive multiple runs over different sub-paths)."""
    pages = [[_s3_object("research/2024/q1/a.pdf")]]
    client = _build_client_mock(pages)
    provider = S3StorageProvider(
        credentials=_DEFAULT_CREDS,
        bucket="b",
        region="us-east-1",
        prefix="research/2024/",
    )
    with patch.object(provider, "_build_client", return_value=client):
        asyncio.run(provider.list_files(prefix="q1/"))

    paginator = client.get_paginator.return_value
    paginator.paginate.assert_called_once_with(Bucket="b", Prefix="research/2024/q1/")


# ----------------------------------------------------------------------
# read_file
# ----------------------------------------------------------------------


def test_read_file_returns_object_bytes() -> None:
    body = MagicMock(name="StreamingBody")
    body.read.return_value = b"hello s3 world"
    client = MagicMock(name="S3Client")
    client.get_object.return_value = {"Body": body}

    provider = S3StorageProvider(credentials=_DEFAULT_CREDS, bucket="b", region="us-east-1")
    with patch.object(provider, "_build_client", return_value=client):
        data = asyncio.run(provider.read_file("research/notes.txt"))

    assert data == b"hello s3 world"
    client.get_object.assert_called_once_with(Bucket="b", Key="research/notes.txt")
    body.close.assert_called_once()


def test_write_file_raises_not_implemented() -> None:
    provider = S3StorageProvider(credentials=_DEFAULT_CREDS, bucket="b", region="us-east-1")
    with pytest.raises(NotImplementedError, match="read-only"):
        asyncio.run(provider.write_file("k", b"data"))


def test_delete_file_raises_not_implemented() -> None:
    provider = S3StorageProvider(credentials=_DEFAULT_CREDS, bucket="b", region="us-east-1")
    with pytest.raises(NotImplementedError, match="read-only"):
        asyncio.run(provider.delete_file("k"))


# ----------------------------------------------------------------------
# check_connection — head_bucket probe
# ----------------------------------------------------------------------


def test_check_connection_succeeds_when_head_bucket_returns() -> None:
    client = MagicMock(name="S3Client")
    client.head_bucket.return_value = {"ResponseMetadata": {"HTTPStatusCode": 200}}
    source = S3Source(credentials=_DEFAULT_CREDS, config=_DEFAULT_CONFIG)
    with patch.object(source._provider, "build_client_sync", return_value=client):
        ok, reason = source.check_connection()
    assert ok is True
    assert reason is None
    client.head_bucket.assert_called_once_with(Bucket="research-bucket")


def test_check_connection_returns_false_with_reason_on_no_such_bucket() -> None:
    from botocore.exceptions import ClientError

    client = MagicMock(name="S3Client")
    client.head_bucket.side_effect = ClientError(
        {"Error": {"Code": "NoSuchBucket", "Message": "The specified bucket does not exist"}},
        "HeadBucket",
    )
    source = S3Source(credentials=_DEFAULT_CREDS, config=_DEFAULT_CONFIG)
    with patch.object(source._provider, "build_client_sync", return_value=client):
        ok, reason = source.check_connection()
    assert ok is False
    assert reason is not None


def test_check_connection_returns_false_on_invalid_credentials() -> None:
    from botocore.exceptions import ClientError

    client = MagicMock(name="S3Client")
    client.head_bucket.side_effect = ClientError(
        {"Error": {"Code": "InvalidAccessKeyId", "Message": "..."}},
        "HeadBucket",
    )
    source = S3Source(credentials=_DEFAULT_CREDS, config=_DEFAULT_CONFIG)
    with patch.object(source._provider, "build_client_sync", return_value=client):
        ok, reason = source.check_connection()
    assert ok is False
    assert reason is not None


# ----------------------------------------------------------------------
# Concurrent client init — race-safety guard
# ----------------------------------------------------------------------


def test_concurrent_list_files_only_builds_one_client() -> None:
    """Two ``list_files`` coroutines awaited via ``asyncio.gather`` must
    share a single boto3 client. Without ``_client_lock`` both would
    observe ``self._client is None`` at the same await point, both
    would dispatch ``_build_client`` to a worker thread, and the
    second assignment would orphan the first client's connection
    pool. The lock guards the check-then-act."""
    pages = [[_s3_object("a.pdf", size=1)]]
    build_call_count = 0

    def slow_build():
        nonlocal build_call_count
        build_call_count += 1
        return _build_client_mock(pages)

    provider = S3StorageProvider(credentials=_DEFAULT_CREDS, bucket="b", region="us-east-1")
    with patch.object(provider, "_build_client", side_effect=slow_build):

        async def _run_concurrent():
            return await asyncio.gather(
                provider.list_files(),
                provider.list_files(),
                provider.list_files(),
            )

        results = asyncio.run(_run_concurrent())

    assert build_call_count == 1
    # All three calls return the same files via the shared client.
    assert all(len(r) == 1 for r in results)


# ----------------------------------------------------------------------
# Source streams + StreamRecord shape
# ----------------------------------------------------------------------


def test_source_streams_returns_one_files_stream() -> None:
    pages = [[_s3_object("a.pdf", size=1)]]
    client = _build_client_mock(pages)
    source = S3Source(credentials=_DEFAULT_CREDS, config=_DEFAULT_CONFIG)
    with patch.object(source._provider, "_build_client", return_value=client):
        streams = source.streams()

    assert len(streams) == 1
    assert streams[0].name == "files"
    assert isinstance(streams[0], S3FilesStream)
    assert streams[0].state_mode == "external"


def test_files_stream_yields_records_with_file_info() -> None:
    pages = [[_s3_object("research/paper.pdf", size=2048, etag="hash-x")]]
    client = _build_client_mock(pages)
    source = S3Source(credentials=_DEFAULT_CREDS, config=_DEFAULT_CONFIG)
    [stream] = source.streams()
    with patch.object(source._provider, "_build_client", return_value=client):

        async def _drain():
            return [r async for r in stream.read_records(sync_mode=None)]  # type: ignore[arg-type]

        records = asyncio.run(_drain())

    assert len(records) == 1
    rec = records[0]
    # External-state file streams populate both data (generic dict)
    # and file_info (FileInfo for the worker's fast path).
    assert rec.file_info is not None
    assert rec.file_info.path == "research/paper.pdf"
    assert rec.data["path"] == "research/paper.pdf"
    assert rec.data["mime_type"] == "application/pdf"


# ----------------------------------------------------------------------
# Error categorization
# ----------------------------------------------------------------------


def test_categorize_config_error() -> None:
    err = S3Source.categorize_error(S3ConfigError("S3 credentials missing"))
    assert err.kind == ConnectorErrorKind.CONFIG_INVALID.value
    assert err.is_terminal is True


def test_categorize_invalid_access_key_maps_to_auth_revoked() -> None:
    from botocore.exceptions import ClientError

    err = S3Source.categorize_error(
        ClientError(
            {"Error": {"Code": "InvalidAccessKeyId", "Message": "key is bad"}},
            "ListObjectsV2",
        )
    )
    assert err.kind == ConnectorErrorKind.AUTH_REVOKED.value
    assert err.is_terminal is True


def test_categorize_signature_mismatch_maps_to_auth_revoked() -> None:
    from botocore.exceptions import ClientError

    err = S3Source.categorize_error(
        ClientError(
            {"Error": {"Code": "SignatureDoesNotMatch", "Message": "..."}},
            "ListObjectsV2",
        )
    )
    assert err.kind == ConnectorErrorKind.AUTH_REVOKED.value


def test_categorize_access_denied_maps_to_permission_drift() -> None:
    from botocore.exceptions import ClientError

    err = S3Source.categorize_error(
        ClientError(
            {"Error": {"Code": "AccessDenied", "Message": "..."}},
            "GetObject",
        )
    )
    assert err.kind == ConnectorErrorKind.PERMISSION_DRIFT.value
    assert err.is_terminal is True


def test_categorize_no_such_bucket_maps_to_folder_not_found() -> None:
    from botocore.exceptions import ClientError

    err = S3Source.categorize_error(
        ClientError(
            {"Error": {"Code": "NoSuchBucket", "Message": "..."}},
            "ListObjectsV2",
        )
    )
    assert err.kind == ConnectorErrorKind.FOLDER_NOT_FOUND.value


def test_categorize_throttling_maps_to_rate_limited() -> None:
    from botocore.exceptions import ClientError

    err = S3Source.categorize_error(
        ClientError(
            {"Error": {"Code": "SlowDown", "Message": "..."}},
            "ListObjectsV2",
        )
    )
    assert err.kind == ConnectorErrorKind.RATE_LIMITED.value
    assert err.is_terminal is False


def test_categorize_no_credentials_error() -> None:
    from botocore.exceptions import NoCredentialsError

    err = S3Source.categorize_error(NoCredentialsError())
    assert err.kind == ConnectorErrorKind.CREDENTIALS_CORRUPTED.value


def test_categorize_unknown_aws_code_falls_through_to_unknown() -> None:
    from botocore.exceptions import ClientError

    err = S3Source.categorize_error(
        ClientError(
            {"Error": {"Code": "WhateverNewCode", "Message": "..."}},
            "ListObjectsV2",
        )
    )
    assert err.kind == ConnectorErrorKind.UNKNOWN.value


def test_categorize_network_error_classified_as_network() -> None:
    err = S3Source.categorize_error(ConnectionError("upstream down"))
    assert err.kind == ConnectorErrorKind.NETWORK.value
