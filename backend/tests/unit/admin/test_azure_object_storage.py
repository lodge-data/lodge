"""Behavioral tests for the Azure Blob object-storage backend."""

from __future__ import annotations

import io
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from azure.core.exceptions import ResourceNotFoundError

from backend.config import Settings
from backend.modules.object_storage import ObjectNotFoundError, get_object_storage
from backend.modules.object_storage.azure import AzureBlobBackend

pytestmark = pytest.mark.unit


def _backend() -> tuple[AzureBlobBackend, MagicMock, MagicMock]:
    service = MagicMock()
    service.url = "https://lodgetest.blob.core.windows.net"
    container = MagicMock()
    service.get_container_client.return_value = container
    with (
        patch("azure.identity.DefaultAzureCredential"),
        patch("azure.storage.blob.BlobServiceClient", return_value=service),
    ):
        backend = AzureBlobBackend(
            account_url="https://lodgetest.blob.core.windows.net",
            container="objects",
        )
    return backend, service, container


def test_put_get_size_delete_and_exists() -> None:
    backend, _, container = _backend()
    blob = container.get_blob_client.return_value
    blob.download_blob.return_value.readall.return_value = b"payload"
    blob.get_blob_properties.return_value.size = 7
    blob.exists.return_value = True

    stored = backend.put("documents/a.bin", b"payload", content_type="application/octet-stream")
    assert stored.size == 7
    assert backend.get("documents/a.bin") == b"payload"
    assert backend.stored_size("documents/a.bin") == 7
    assert backend.exists("documents/a.bin") is True
    backend.delete("documents/a.bin")

    blob.upload_blob.assert_called_once()
    blob.download_blob.assert_called_once_with(
        timeout=30,
        connection_timeout=30,
        read_timeout=30,
    )
    blob.get_blob_properties.assert_called_once_with(
        timeout=30,
        connection_timeout=30,
        read_timeout=30,
    )
    blob.exists.assert_called_once_with(
        timeout=30,
        connection_timeout=30,
        read_timeout=30,
    )
    blob.delete_blob.assert_called_once_with(delete_snapshots="include")


def test_missing_read_normalizes_exception() -> None:
    backend, _, container = _backend()
    container.get_blob_client.return_value.download_blob.side_effect = ResourceNotFoundError(
        "missing"
    )
    with pytest.raises(ObjectNotFoundError):
        backend.get("missing.bin")


def test_download_to_streams_blob_chunks() -> None:
    backend, _, container = _backend()
    container.get_blob_client.return_value.download_blob.return_value.chunks.return_value = [
        b"first",
        b"-second",
    ]
    destination = io.BytesIO()

    assert backend.download_to("documents/a.bin", destination) == 12
    assert destination.getvalue() == b"first-second"
    container.get_blob_client.return_value.download_blob.assert_called_once_with(
        timeout=30,
        connection_timeout=30,
        read_timeout=30,
    )


def test_graph_download_uses_remaining_deadline(monkeypatch) -> None:
    backend, _, container = _backend()
    container.get_blob_client.return_value.download_blob.return_value.chunks.return_value = [
        b"payload"
    ]
    destination = io.BytesIO()

    class _Deadline:
        def check(self) -> None:
            return

        def remaining_seconds(self) -> float:
            return 7.9

    monkeypatch.setattr(
        "backend.modules.object_storage.azure.active_graph_deadline",
        lambda: _Deadline(),
    )

    assert backend.download_to("documents/a.bin", destination) == 7
    container.get_blob_client.return_value.download_blob.assert_called_once_with(
        timeout=7,
        connection_timeout=7,
        read_timeout=7,
    )


@pytest.mark.parametrize("method", ["stored_size", "exists"])
def test_graph_metadata_read_does_not_start_after_expired_deadline(
    monkeypatch, method: str
) -> None:
    backend, _, container = _backend()

    class _Expired:
        def check(self) -> None:
            raise RuntimeError("expired")

        def remaining_seconds(self) -> float:
            return 0.0

    monkeypatch.setattr(
        "backend.modules.object_storage.azure.active_graph_deadline",
        lambda: _Expired(),
    )

    with pytest.raises(RuntimeError, match="expired"):
        getattr(backend, method)("documents/a.bin")
    assert not container.get_blob_client.return_value.get_blob_properties.called
    assert not container.get_blob_client.return_value.exists.called


def test_usage_excludes_health_probe_and_caps_metadata() -> None:
    backend, _, container = _backend()
    container.list_blobs.return_value = [
        SimpleNamespace(name="_health_probe", size=2),
        SimpleNamespace(name="documents/a", size=11),
        SimpleNamespace(name="documents/b", size=13),
    ]
    usage = backend.usage()
    assert usage.backend_type == "azure"
    assert usage.total_bytes == 24
    assert usage.object_count == 2
    assert usage.reserved_keys_excluded == 1


def test_identity_signed_url_uses_user_delegation_key() -> None:
    backend, service, container = _backend()
    service.get_user_delegation_key.return_value = object()
    container.get_blob_client.return_value.url = (
        "https://lodgetest.blob.core.windows.net/objects/documents/a.bin"
    )
    with patch("azure.storage.blob.generate_blob_sas", return_value="sig=token") as generate:
        url = backend.generate_download_url("documents/a.bin", expires_in_seconds=60)
    assert url.endswith("?sig=token")
    assert generate.call_args.kwargs["account_name"] == "lodgetest"
    assert "user_delegation_key" in generate.call_args.kwargs


def test_connection_string_signed_url_uses_account_key() -> None:
    service = MagicMock()
    service.url = "https://lodgetest.blob.core.windows.net"
    container = service.get_container_client.return_value
    container.get_blob_client.return_value.url = (
        "https://lodgetest.blob.core.windows.net/objects/documents/a.bin"
    )
    connection_string = (
        "AccountName=lodgetest;AccountKey=base64key==;"
        "EndpointSuffix=core.windows.net"
    )
    with patch(
        "azure.storage.blob.BlobServiceClient.from_connection_string",
        return_value=service,
    ):
        backend = AzureBlobBackend(container="objects", connection_string=connection_string)
    with patch("azure.storage.blob.generate_blob_sas", return_value="sig=token") as generate:
        backend.generate_download_url("documents/a.bin", expires_in_seconds=60)
    assert generate.call_args.kwargs["account_key"] == "base64key=="
    service.get_user_delegation_key.assert_not_called()


def test_factory_builds_azure_backend() -> None:
    cfg = Settings(
        object_storage_backend="azure",
        object_storage_azure_account_url="https://lodgetest.blob.core.windows.net",
        object_storage_azure_container="objects",
    )
    with patch(
        "backend.modules.object_storage.factory.AzureBlobBackend",
        return_value=MagicMock(),
    ) as backend_cls:
        get_object_storage(cfg)
    backend_cls.assert_called_once_with(
        account_url="https://lodgetest.blob.core.windows.net",
        container="objects",
        connection_string=None,
    )


def test_complete_usage_lists_past_the_display_cap(monkeypatch) -> None:
    import backend.modules.object_storage.azure as azure_module

    monkeypatch.setattr(azure_module, "_USAGE_MAX_OBJECTS", 2)
    backend, _, container = _backend()
    container.list_blobs.side_effect = lambda **_kwargs: iter(
        [SimpleNamespace(name=f"documents/{i}", size=10) for i in range(5)]
    )

    display = backend.usage()
    complete = backend.usage(complete=True)

    assert (display.object_count, display.truncated) == (2, True)
    assert (complete.object_count, complete.total_bytes, complete.truncated) == (5, 50, False)


def test_complete_usage_that_fails_partway_is_incomplete() -> None:
    backend, _, container = _backend()

    def failing(**_kwargs):
        yield SimpleNamespace(name="documents/a", size=10)
        raise RuntimeError("listing failed partway")

    container.list_blobs.side_effect = failing

    assert backend.usage_for_prefix("documents/", complete=True).truncated is True
