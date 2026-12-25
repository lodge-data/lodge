"""Tests for the paged, read-only Azure Blob source connector."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from backend.core.connectors.sources import SourceRegistry
from backend.core.connectors.sources.azure_blob import AzureBlobSource
from backend.core.storage.azure_blob import AzureBlobConfigError, AzureBlobStorageProvider

pytestmark = pytest.mark.unit

_CONFIG = {
    "account_url": "https://lodgetest.blob.core.windows.net",
    "container": "imports",
    "prefix": "archive/",
}


def _blob(name: str, size: int = 10) -> SimpleNamespace:
    return SimpleNamespace(
        name=name,
        size=size,
        etag='"etag"',
        last_modified=datetime(2026, 7, 19, tzinfo=timezone.utc),
        content_settings=SimpleNamespace(content_type=None),
    )


def _provider(pages: list[list[SimpleNamespace]]) -> tuple[AzureBlobStorageProvider, MagicMock]:
    service = MagicMock()
    container = MagicMock()
    service.get_container_client.return_value = container
    page_source = MagicMock()
    page_source.by_page.return_value = iter(pages)
    container.list_blobs.return_value = page_source
    with (
        patch("azure.identity.DefaultAzureCredential"),
        patch("azure.storage.blob.BlobServiceClient", return_value=service),
    ):
        provider = AzureBlobStorageProvider(
            credentials={},
            account_url=_CONFIG["account_url"],
            container=_CONFIG["container"],
            prefix=_CONFIG["prefix"],
        )
    return provider, container


def test_registered_spec_uses_ambient_identity() -> None:
    assert SourceRegistry.get("azure_blob") is AzureBlobSource
    spec = AzureBlobSource.spec()
    assert spec.config_schema["required"] == ["account_url", "container"]
    assert spec.credentials_schema.get("required") is None
    assert AzureBlobSource.OUTPUT_KINDS == ("documents", "tables")
    extraction = spec.config_schema["properties"]["document_extraction"]
    assert extraction["properties"]["engine"]["enum"] == ["standard", "codex_vision"]
    assert extraction["properties"]["model"]["default"] == "auto"
    assert extraction["properties"]["verification"]["enum"] == ["flagged", "all"]
    assert extraction["properties"]["parallel_pages"] == {
        "type": "integer",
        "title": "Parallel extraction tasks",
        "minimum": 1,
        "maximum": 16,
        "default": 4,
        "description": (
            "Maximum PDF pages transcribed concurrently across all documents "
            "in this connector sync."
        ),
    }


def test_provider_rejects_missing_scope() -> None:
    with pytest.raises(AzureBlobConfigError, match="account URL"):
        AzureBlobStorageProvider(credentials={}, account_url="", container="imports")
    with pytest.raises(AzureBlobConfigError, match="container"):
        AzureBlobStorageProvider(
            credentials={},
            account_url=_CONFIG["account_url"],
            container="",
        )


@pytest.mark.parametrize(
    "account_url",
    [
        "http://lodgetest.blob.core.windows.net",
        "https://127.0.0.1",
        "https://lodgetest.blob.core.windows.net.evil.example",
        "https://lodgetest.blob.core.windows.net/path",
    ],
)
def test_provider_rejects_non_azure_or_unsafe_endpoints(account_url: str) -> None:
    with pytest.raises(AzureBlobConfigError, match="HTTPS Azure Blob"):
        AzureBlobStorageProvider(credentials={}, account_url=account_url, container="imports")


def test_connection_string_cannot_override_blob_endpoint() -> None:
    credentials = {
        "connection_string": (
            "AccountName=lodgetest;AccountKey=secret;BlobEndpoint=https://127.0.0.1/internal"
        )
    }
    with pytest.raises(AzureBlobConfigError, match="Custom BlobEndpoint"):
        AzureBlobStorageProvider(
            credentials=credentials,
            account_url=_CONFIG["account_url"],
            container="imports",
        )


def test_paged_listing_preserves_metadata_and_prefix() -> None:
    provider, container = _provider(
        [[_blob("archive/a.pdf", 11), _blob("archive/folder/", 0)], [_blob("archive/b.txt", 13)]]
    )
    files = asyncio.run(provider.list_files())
    assert [item.path for item in files] == ["archive/a.pdf", "archive/b.txt"]
    assert files[0].mime_type == "application/pdf"
    assert files[0].content_hash == "etag"
    assert files[0].folder_path == "archive"
    container.list_blobs.assert_called_once_with(name_starts_with="archive/")


def test_extension_filter_and_read() -> None:
    provider, container = _provider([[_blob("archive/a.PDF"), _blob("archive/b.txt")]])
    files = asyncio.run(provider.list_files(extensions=["pdf"]))
    assert [item.path for item in files] == ["archive/a.PDF"]
    container.get_blob_client.return_value.download_blob.return_value.readall.return_value = b"pdf"
    assert asyncio.run(provider.read_file("archive/a.PDF")) == b"pdf"


def test_source_connection_probe_and_stream() -> None:
    provider, container = _provider([[_blob("archive/a.pdf")]])
    with patch(
        "backend.core.storage.azure_blob.AzureBlobStorageProvider",
        return_value=provider,
    ):
        source = AzureBlobSource(credentials={}, config=_CONFIG)
    assert source.check_connection() == (True, None)

    async def collect() -> list[str]:
        records = []
        async for record in source.streams()[0].read_records("full_refresh"):
            records.append(record.data["path"])
        return records

    assert asyncio.run(collect()) == ["archive/a.pdf"]
    container.get_container_properties.assert_called_once()


def test_connector_is_read_only() -> None:
    provider, _ = _provider([])
    with pytest.raises(NotImplementedError, match="read-only"):
        asyncio.run(provider.write_file("x", b"x"))
    with pytest.raises(NotImplementedError, match="read-only"):
        asyncio.run(provider.delete_file("x"))
