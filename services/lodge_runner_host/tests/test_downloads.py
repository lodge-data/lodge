"""Resumable downloads and integrity failures."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from lodge_runner_host.client import LodgeClient
from lodge_runner_host.config import RetryPolicy
from lodge_runner_host.download import download
from lodge_runner_host.errors import DownloadError
from lodge_runner_host.tests.fakes import (
    BASE_URL,
    BUNDLE_URL,
    TABLE_URL,
    TOKEN,
    VIDEO_URL,
    Blob,
    FakeLodge,
    bundle_files,
    make_claim,
    make_tar_gz,
    run_host,
    sha256_hex,
)

VIDEO = bytes(range(256)) * 40
TABLE = b"PAR1-context-table-bytes"


def _client(fake: FakeLodge, attempts: int = 4) -> LodgeClient:
    return LodgeClient(
        BASE_URL,
        TOKEN,
        RetryPolicy(attempts=attempts, base_seconds=0.01, max_seconds=0.02),
        transport=fake.transport(),
    )


def _download(fake: FakeLodge, url: str, dest: Path, data: bytes, sha: str | None) -> None:
    client = _client(fake)
    try:
        download(
            client,
            url,
            dest,
            expected_size=len(data),
            expected_sha256=sha,
            chunk_bytes=64,
            label="input 'prediction'",
            should_abort=lambda: None,
        )
    finally:
        client.close()


def test_media_download_resumes_with_range_after_drop(fake: FakeLodge, tmp_path: Path) -> None:
    fake.blobs[VIDEO_URL] = Blob(VIDEO, drop_first_after=3000)
    dest = tmp_path / "video.mp4"

    _download(fake, VIDEO_URL, dest, VIDEO, sha256_hex(VIDEO))

    assert dest.read_bytes() == VIDEO
    ranges = [request["range"] for request in fake.blobs[VIDEO_URL].requests]
    assert len(ranges) == 2 and ranges[0] is None
    resumed_at = int(ranges[1].removeprefix("bytes=").removesuffix("-"))
    assert 0 < resumed_at <= 3000
    assert all(request["auth"] is None for request in fake.blobs[VIDEO_URL].requests)


def test_objects_url_ignoring_range_restarts_from_zero(fake: FakeLodge, tmp_path: Path) -> None:
    fake.blobs[TABLE_URL] = Blob(VIDEO, ranges=False, drop_first_after=2500)
    dest = tmp_path / "table.parquet"

    _download(fake, TABLE_URL, dest, VIDEO, sha256_hex(VIDEO))

    assert dest.read_bytes() == VIDEO
    ranges = [request["range"] for request in fake.blobs[TABLE_URL].requests]
    assert len(ranges) == 2 and ranges[0] is None and ranges[1].startswith("bytes=")


def test_download_size_overrun_is_rejected(fake: FakeLodge, tmp_path: Path) -> None:
    fake.blobs[VIDEO_URL] = Blob(VIDEO + b"extra")
    with pytest.raises(DownloadError, match="more than the expected"):
        _download(fake, VIDEO_URL, tmp_path / "v", VIDEO, None)


def test_download_permanent_http_error(fake: FakeLodge, tmp_path: Path) -> None:
    with pytest.raises(DownloadError, match="HTTP 404"):
        _download(fake, "/api/media/missing", tmp_path / "v", VIDEO, None)


def test_download_rejects_absolute_capability_url(fake: FakeLodge, tmp_path: Path) -> None:
    with pytest.raises(DownloadError, match="relative to the Lodge origin"):
        _download(fake, "https://evil.example/api/media/x", tmp_path / "v", VIDEO, None)


def test_download_retries_5xx_then_gives_up(tmp_path: Path) -> None:
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(503)

    client = LodgeClient(
        BASE_URL,
        TOKEN,
        RetryPolicy(attempts=3, base_seconds=0.01, max_seconds=0.02),
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(DownloadError, match="after 3 attempts without progress"):
        download(
            client,
            VIDEO_URL,
            tmp_path / "v",
            expected_size=10,
            expected_sha256=None,
            chunk_bytes=64,
            label="input",
            should_abort=lambda: None,
        )
    client.close()
    assert len(calls) == 3


def _serve(fake: FakeLodge, bundle: bytes, video: bytes = VIDEO) -> None:
    fake.blobs[BUNDLE_URL] = Blob(bundle)
    fake.blobs[VIDEO_URL] = Blob(video)
    fake.blobs[TABLE_URL] = Blob(TABLE)


def test_bundle_sha_mismatch_fails_without_executing(fake: FakeLodge, tmp_path: Path) -> None:
    bundle = make_tar_gz(bundle_files())
    _serve(fake, bundle)
    probe = tmp_path / "probe.json"
    fake.claim_responses.append(
        make_claim(
            bundle=bundle,
            video=VIDEO,
            table=TABLE,
            params={"probe": str(probe)},
            bundle_sha="0" * 64,
        )
    )

    assert run_host(fake, tmp_path / "work") == 0

    assert len(fake.completes) == 1
    complete = fake.completes[0]
    assert complete["status"] == "failed"
    assert complete["error_message"].startswith("bundle sha256 mismatch: expected " + "0" * 64)
    assert complete["result_manifest"] is None
    assert not probe.exists()
    assert fake.blobs[VIDEO_URL].requests == []
    assert set(fake.uploads) <= {"run.log"}
    assert list((tmp_path / "work" / "runs").iterdir()) == []


def test_input_sha_mismatch_fails(fake: FakeLodge, tmp_path: Path) -> None:
    bundle = make_tar_gz(bundle_files())
    _serve(fake, bundle)
    probe = tmp_path / "probe.json"
    fake.claim_responses.append(
        make_claim(
            bundle=bundle,
            video=VIDEO,
            table=TABLE,
            params={"probe": str(probe)},
            video_sha="f" * 64,
        )
    )

    assert run_host(fake, tmp_path / "work") == 0

    complete = fake.completes[0]
    assert complete["status"] == "failed"
    assert complete["error_message"].startswith("input 'prediction' sha256 mismatch")
    assert not probe.exists()
    assert list((tmp_path / "work" / "runs").iterdir()) == []


def test_input_size_mismatch_fails(fake: FakeLodge, tmp_path: Path) -> None:
    bundle = make_tar_gz(bundle_files())
    _serve(fake, bundle, video=VIDEO[:-10])
    fake.claim_responses.append(make_claim(bundle=bundle, video=VIDEO, table=TABLE))

    assert run_host(fake, tmp_path / "work") == 0

    complete = fake.completes[0]
    assert complete["status"] == "failed"
    assert "input 'prediction'" in complete["error_message"]
