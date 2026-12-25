from __future__ import annotations

import hashlib
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from azure.core.pipeline.transport import HttpResponse, HttpTransport
from azure.storage.blob import BlobClient, StorageStreamDownloader

from lodge_model_serving import manifest
from lodge_model_serving.managed_runtime import download_bundle
from lodge_model_serving.manifest import ServingConfigurationError, download_verified_blob


class ResponseBody(list[bytes]):
    """Azure attaches blob metadata to its transport's streaming iterable."""


class RangeResponse(HttpResponse):
    def __init__(self, request: Any, payload: bytes, start: int, end: int) -> None:
        super().__init__(request, None)
        self.status_code = 206
        self.reason = "Partial Content"
        self.headers = {
            "Content-Length": str(end - start + 1),
            "Content-Range": f"bytes {start}-{end}/{len(payload)}",
            "Content-Type": "application/octet-stream",
            "ETag": '"frozen-artifact"',
        }
        self.payload = payload[start : end + 1]

    def body(self) -> bytes:
        return self.payload

    def stream_download(self, _pipeline: Any, **_kwargs: Any):
        body = ResponseBody([self.payload])
        body.content_length = len(self.payload)
        return body


class RangeTransport(HttpTransport):
    """Exercise the real Azure SDK's concurrent range downloader without cloud writes."""

    def __init__(self, payload: bytes, *, fail_after_first: bool = False) -> None:
        self.payload = payload
        self.fail_after_first = fail_after_first
        self.lock = threading.Lock()
        self.ranges: list[tuple[int, int]] = []
        self.active = 0
        self.peak = 0

    def open(self) -> None:
        pass

    def close(self) -> None:
        pass

    def __exit__(self, *_args: Any) -> None:
        self.close()

    def send(self, request: Any, **_kwargs: Any) -> HttpResponse:
        raw_range = request.headers["x-ms-range"].removeprefix("bytes=")
        start, end = (int(value) for value in raw_range.split("-"))
        end = min(end, len(self.payload) - 1)
        with self.lock:
            self.ranges.append((start, end))
            self.active += 1
            self.peak = max(self.peak, self.active)
        try:
            if start and self.fail_after_first:
                raise RuntimeError("artifact transport interrupted")
            # Delay earlier ranges longer so the final stream position cannot
            # stand in for the complete size after out-of-order writes.
            time.sleep(0.005 + (3 - (start // 1024) % 4) * 0.002)
            return RangeResponse(request, self.payload, start, end)
        finally:
            with self.lock:
                self.active -= 1


@pytest.fixture
def range_client(monkeypatch: pytest.MonkeyPatch):
    def install(payload: bytes, *, fail_after_first: bool = False) -> RangeTransport:
        transport = RangeTransport(payload, fail_after_first=fail_after_first)

        @contextmanager
        def client(url: str, **_kwargs: Any):
            with BlobClient.from_blob_url(
                url,
                transport=transport,
                max_single_get_size=1024,
                max_chunk_get_size=1024,
            ) as blob:
                yield blob

        monkeypatch.setattr(manifest, "_blob_client", client)
        return transport

    return install


def test_parallel_sdk_download_preserves_all_bytes_and_bounds_ranges(
    tmp_path: Path, range_client, monkeypatch: pytest.MonkeyPatch
):
    def reject_whole_blob_buffer(*_args: Any, **_kwargs: Any):
        raise AssertionError("Model artifacts must not be buffered in full")

    monkeypatch.setattr(StorageStreamDownloader, "readall", reject_whole_blob_buffer)
    payload = bytes(range(256)) * 137
    transport = range_client(payload)
    target = tmp_path / "model.safetensors"
    download_verified_blob(
        "https://example.blob.core.windows.net/models/weights",
        target,
        managed_identity_client_id=None,
        expected_size=len(payload),
        expected_sha256=hashlib.sha256(payload).hexdigest(),
    )
    assert target.read_bytes() == payload
    assert 1 < transport.peak <= 4
    assert sorted(transport.ranges) == [
        (start, min(start + 1023, len(payload) - 1)) for start in range(0, len(payload), 1024)
    ]


@pytest.mark.parametrize("mismatch", ["size", "hash", "transport"])
def test_managed_bundle_fails_closed_and_removes_partial_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, range_client, mismatch: str
):
    payload = bytes(range(256)) * 137
    range_client(payload, fail_after_first=mismatch == "transport")
    root = tmp_path / "bundle"
    root.mkdir()
    monkeypatch.setattr("lodge_model_serving.managed_runtime.mkdtemp", lambda **_kwargs: str(root))
    expected = RuntimeError if mismatch == "transport" else ServingConfigurationError
    with pytest.raises(expected):
        download_bundle(
            {
                "artifacts": [
                    {
                        "path": "model.safetensors",
                        "url": "https://example.blob.core.windows.net/models/weights",
                        "size_bytes": len(payload) + (mismatch == "size"),
                        "sha256": "0" * 64
                        if mismatch == "hash"
                        else hashlib.sha256(payload).hexdigest(),
                    }
                ]
            }
        )
    assert not root.exists()


def test_blob_url_still_requires_https_and_container(tmp_path: Path):
    for url in ["http://example.invalid/models/weights", "https://example.invalid/weights"]:
        with pytest.raises(ServingConfigurationError):
            download_verified_blob(
                url,
                tmp_path / "weights",
                managed_identity_client_id=None,
                expected_size=1,
                expected_sha256="0" * 64,
            )
