from __future__ import annotations

from collections import namedtuple

import pytest

from backend.modules.web_corpus.storage_safety import (
    LARGE_CRAWL_ENCRYPTION_THRESHOLD_PAGES,
    WebCorpusStoragePostureError,
    validate_large_crawl_storage_posture,
    validate_local_crawl_disk_headroom,
)

pytestmark = pytest.mark.unit
_DiskUsage = namedtuple("usage", ("total", "used", "free"))


def test_large_crawl_requires_object_storage_encryption() -> None:
    with pytest.raises(WebCorpusStoragePostureError, match="encrypted object storage"):
        validate_large_crawl_storage_posture(
            object_storage_encryption_key="",
            planned_fetch_budget=LARGE_CRAWL_ENCRYPTION_THRESHOLD_PAGES,
        )


def test_storage_posture_allows_small_or_explicit_unencrypted_runs() -> None:
    validate_large_crawl_storage_posture(
        object_storage_encryption_key="",
        planned_fetch_budget=LARGE_CRAWL_ENCRYPTION_THRESHOLD_PAGES - 1,
    )
    validate_large_crawl_storage_posture(
        object_storage_encryption_key="",
        planned_fetch_budget=LARGE_CRAWL_ENCRYPTION_THRESHOLD_PAGES,
        allow_unencrypted_object_storage=True,
    )


def test_storage_posture_accepts_configured_encryption_key() -> None:
    validate_large_crawl_storage_posture(
        object_storage_encryption_key="configured",
        planned_fetch_budget=LARGE_CRAWL_ENCRYPTION_THRESHOLD_PAGES,
    )


def test_local_disk_headroom_rejects_plan_that_can_exhaust_disk(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    usage = _DiskUsage(100 * 1024**2, 90 * 1024**2, 10 * 1024**2)
    monkeypatch.setattr("shutil.disk_usage", lambda _path: usage)

    with pytest.raises(WebCorpusStoragePostureError, match="local object-storage disk"):
        validate_local_crawl_disk_headroom(
            object_storage_backend="local",
            storage_root=str(tmp_path),
            object_storage_local_root="",
            planned_fetch_budget=100,
            max_response_bytes=1024 * 1024,
            min_free_disk_mib=20,
            disk_safety_multiplier=1,
        )


def test_local_disk_headroom_accepts_plan_with_required_reserve(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    usage = _DiskUsage(500 * 1024**2, 100 * 1024**2, 400 * 1024**2)
    monkeypatch.setattr("shutil.disk_usage", lambda _path: usage)

    headroom = validate_local_crawl_disk_headroom(
        object_storage_backend="local",
        storage_root=str(tmp_path / "missing" / "objects"),
        object_storage_local_root="",
        planned_fetch_budget=100,
        max_response_bytes=1024 * 1024,
        min_free_disk_mib=20,
        disk_safety_multiplier=1,
    )

    assert headroom is not None
    assert headroom.free_mib == 400
    assert headroom.required_mib == 120
    assert headroom.estimated_payload_mib == 100
    assert headroom.reserve_mib == 20


def test_disk_headroom_skips_non_local_object_storage(tmp_path) -> None:
    assert (
        validate_local_crawl_disk_headroom(
            object_storage_backend="s3",
            storage_root=str(tmp_path),
            object_storage_local_root="",
            planned_fetch_budget=1_000_000,
            max_response_bytes=5_000_000,
        )
        is None
    )
