"""Copies preserve authored bytes and cannot inherit active credentials or outputs."""

import io
from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar
from types import SimpleNamespace

import pytest

from backend.modules.assets import AssetKind
from backend.modules.library.transfers.blob_stream import ObjectReadStream
from backend.modules.library.transfers.configuration import configuration, safe_connector_config
from backend.modules.object_storage.base import StoredObject
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.object_storage.streaming import CheckedFile, verify_upload


def test_transfer_admission_uses_only_registered_domain_capabilities():
    from backend.core.authz.capabilities import validate_capability_list
    from backend.modules.library.transfers.admission import _DOMAIN

    names = {name for capabilities in _DOMAIN.values() for name in capabilities if name is not None}
    assert set(validate_capability_list(names)) == names


def test_nested_connector_secrets_and_undeclared_fields_are_not_copied():
    schema = {
        "properties": {
            "host": {},
            "options": {"properties": {"database": {}, "password": {"x-lodge-secret": True}}},
            "headers": {"items": {"properties": {"name": {}, "token": {"format": "password"}}}},
        }
    }
    source = {
        "host": "db",
        "unknown": "credential",
        "options": {"database": "research", "password": "secret"},
        "headers": [{"name": "Header", "token": "private"}],
    }
    assert safe_connector_config(source, schema) == {
        "host": "db",
        "options": {"database": "research"},
        "headers": [{"name": "Header"}],
    }


def test_transform_copy_resets_execution_and_preserves_independent_complete_code():
    source = SimpleNamespace(
        display_name="Analysis",
        description="Description",
        kind="python",
        operation_kind="code",
        operation_config={"nested": ["value"]},
        source_code="x=" + "1" * 10000,
        inputs=[{"kind": "datatable", "id": "table"}],
    )
    result = configuration(AssetKind.TRANSFORM, source)
    assert result["source_code"] == source.source_code
    assert result["schedule_cron"] is None and result["output_asset_id"] is None
    assert result["auto_rerun_on_upstream"] is False and result["published_at"] is None
    result["operation_config"]["nested"].append("copy")
    assert source.operation_config == {"nested": ["value"]}


def test_object_stream_reads_every_byte_with_bounded_reads_and_cancellation():
    data = bytes(range(256)) * 1000
    calls = []

    class Reader:
        size = len(data)
        downloaded_bytes = 0

        def read(self, offset, length):
            calls.append(length)
            return data[offset : offset + length]

    ticks = []
    with io.BufferedReader(ObjectReadStream(Reader(), lambda: ticks.append(True)), 4096) as stream:
        assert stream.read(17) == data[:17]
        assert stream.seek(-11, io.SEEK_END) == len(data) - 11
        assert stream.read() == data[-11:]
        stream.seek(0)
        assert b"".join(iter(lambda: stream.read(3000), b"")) == data
    assert max(calls) <= 8192 and ticks

    def cancelled():
        raise InterruptedError("cancelled")

    with io.BufferedReader(ObjectReadStream(Reader(), cancelled), 4096) as stream:
        with pytest.raises(InterruptedError):
            stream.read(1)


@pytest.mark.parametrize("package", [False, True])
def test_cloud_reader_thread_retains_admitted_scope_and_cancellation(package):
    scope = ContextVar("library_test_scope", default=None)
    ticks = []

    def checkpoint():
        assert scope.get() == "admitted-viewer"
        ticks.append(True)
        if len(ticks) > 1:
            raise InterruptedError("Persisted cancel request")

    class Reader:
        size = 32

        def read(self, offset, length):
            assert scope.get() == "admitted-viewer"
            return b"x" * length

    token = scope.set("admitted-viewer")
    try:
        stream = (
            CheckedFile(io.BytesIO(b"x" * 32), checkpoint)
            if package
            else ObjectReadStream(Reader(), checkpoint)
        )
    finally:
        scope.reset(token)
    with stream, ThreadPoolExecutor(max_workers=1) as provider:
        assert provider.submit(stream.read, 8).result() == b"x" * 8
        with pytest.raises(InterruptedError, match="Persisted cancel request"):
            provider.submit(stream.read, 8).result()
    assert scope.get() is None


def test_cloud_upload_unknown_size_is_verified_against_complete_stored_object(tmp_path):
    storage = LocalFilesystemBackend(tmp_path)
    key, payload = "immutable-destination", b"Complete original" * 10000
    storage.put(key, payload)
    receipt = StoredObject(key=key, size=-1, content_type="application/octet-stream")
    assert verify_upload(storage, key, receipt, len(payload)) == len(payload)
    with pytest.raises(IOError, match="incomplete"):
        verify_upload(storage, key, receipt, len(payload) + 1)
    with pytest.raises(IOError, match="incomplete"):
        verify_upload(
            storage,
            key,
            StoredObject(key="other", size=len(payload), content_type=None),
            len(payload),
        )


def test_short_original_object_read_cannot_silently_truncate_copy():
    reader = SimpleNamespace(size=20, read=lambda offset, size: b"short")
    with ObjectReadStream(reader, lambda: None) as stream:
        with pytest.raises(IOError, match="incomplete"):
            stream.read()
