"""A run refuses, before downloading, a bundle whose archive and expanded tree cannot fit."""

from __future__ import annotations

import shutil
from collections import namedtuple
from pathlib import Path

import pytest

from lodge_runner_host import fsutil
from lodge_runner_host.errors import PreparationError
from lodge_runner_host.fsutil import check_bundle_disk
from lodge_runner_host.tests.fakes import (
    BUNDLE_URL,
    TABLE_URL,
    VIDEO_URL,
    Blob,
    FakeLodge,
    bundle_files,
    make_claim,
    make_tar_gz,
    run_host,
)

_Usage = namedtuple("_Usage", "total used free")
VIDEO = bytes(range(256)) * 40
TABLE = b"PAR1-context-table-bytes"


def _free(monkeypatch: pytest.MonkeyPatch, free: int) -> None:
    monkeypatch.setattr(fsutil.shutil, "disk_usage", lambda _path: _Usage(free, 0, free))


def test_archive_and_expanded_tree_must_fit_together(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _free(monkeypatch, 3 * 1024**3)

    check_bundle_disk(1024**3, 2 * 1024**3, tmp_path / "bundle.tar.gz")
    with pytest.raises(PreparationError, match="not enough disk for the model bundle"):
        check_bundle_disk(1024**3, 2 * 1024**3 + 1, tmp_path / "bundle.tar.gz")


def test_a_partial_archive_from_an_earlier_attempt_counts_as_already_on_disk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive = tmp_path / "bundle.tar.gz"
    archive.write_bytes(b"x" * 600)
    _free(monkeypatch, 500)

    check_bundle_disk(1000, 100, archive)
    with pytest.raises(PreparationError):
        check_bundle_disk(1000, 101, archive)


def test_without_an_expanded_size_only_the_archive_is_checked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _free(monkeypatch, 1000)

    check_bundle_disk(1000, None, tmp_path / "bundle.zip")
    with pytest.raises(PreparationError):
        check_bundle_disk(1001, None, tmp_path / "bundle.zip")


def test_a_run_whose_bundle_cannot_fit_fails_without_downloading_it(
    fake: FakeLodge, tmp_path: Path
) -> None:
    bundle = make_tar_gz(bundle_files())
    served = Blob(bundle)
    fake.blobs[BUNDLE_URL] = served
    fake.blobs[VIDEO_URL] = Blob(VIDEO)
    fake.blobs[TABLE_URL] = Blob(TABLE)
    claim = make_claim(bundle=bundle, video=VIDEO, table=TABLE, params={"mode": "ok"})
    work = tmp_path / "work"
    work.mkdir()
    too_big = shutil.disk_usage(work).free + 1
    claim["manifest"]["model_version"]["artifact_extracted_bytes"] = too_big
    fake.claim_responses.append(claim)

    assert run_host(fake, work) == 0

    assert fake.completes[0]["status"] == "failed"
    assert "not enough disk for the model bundle" in fake.completes[0]["error_message"]
    assert served.requests == []


def test_a_run_whose_bundle_fits_reports_success(fake: FakeLodge, tmp_path: Path) -> None:
    bundle = make_tar_gz(bundle_files())
    fake.blobs[BUNDLE_URL] = Blob(bundle)
    fake.blobs[VIDEO_URL] = Blob(VIDEO)
    fake.blobs[TABLE_URL] = Blob(TABLE)
    claim = make_claim(bundle=bundle, video=VIDEO, table=TABLE, params={"mode": "ok"})
    claim["manifest"]["model_version"]["artifact_extracted_bytes"] = 4096
    fake.claim_responses.append(claim)

    assert run_host(fake, tmp_path / "work") == 0

    assert fake.completes[0]["status"] == "succeeded", fake.completes
