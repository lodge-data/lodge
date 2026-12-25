"""Storage posture checks for raw web-corpus crawls."""

from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path

LARGE_CRAWL_ENCRYPTION_THRESHOLD_PAGES = 10_000
DEFAULT_WEB_CORPUS_MIN_FREE_DISK_MIB = 20_480
DEFAULT_WEB_CORPUS_DISK_SAFETY_MULTIPLIER = 1.25
_MIB = 1024 * 1024


class WebCorpusStoragePostureError(RuntimeError):
    """Raised when a large raw crawl would persist unencrypted blobs."""


@dataclass(frozen=True)
class WebCorpusDiskHeadroom:
    """Disk-space posture for a planned local web-corpus crawl."""

    checked_path: str
    free_mib: float
    required_mib: float
    estimated_payload_mib: float
    reserve_mib: float


def validate_large_crawl_storage_posture(
    *,
    object_storage_encryption_key: str,
    planned_fetch_budget: int,
    allow_unencrypted_object_storage: bool = False,
) -> None:
    if planned_fetch_budget < LARGE_CRAWL_ENCRYPTION_THRESHOLD_PAGES:
        return
    if object_storage_encryption_key.strip():
        return
    if allow_unencrypted_object_storage:
        return
    raise WebCorpusStoragePostureError(
        "large web-corpus crawls require encrypted object storage. "
        "Set LODGE_OBJECT_STORAGE_ENCRYPTION_KEY to a Fernet key, reduce the "
        f"planned crawl below {LARGE_CRAWL_ENCRYPTION_THRESHOLD_PAGES} pages, "
        "or pass --allow-unencrypted-object-storage for a deliberate local run."
    )


def validate_local_crawl_disk_headroom(
    *,
    object_storage_backend: str,
    storage_root: str,
    object_storage_local_root: str,
    planned_fetch_budget: int,
    max_response_bytes: int,
    min_free_disk_mib: float = DEFAULT_WEB_CORPUS_MIN_FREE_DISK_MIB,
    disk_safety_multiplier: float = DEFAULT_WEB_CORPUS_DISK_SAFETY_MULTIPLIER,
) -> WebCorpusDiskHeadroom | None:
    """Fail fast when a local raw crawl can outgrow available disk.

    The web-corpus crawler writes raw/text/markdown/structured blobs into object
    storage. For local filesystem storage that means a high-page-count crawl can
    consume the developer or single-node host disk. S3-backed deployments do not
    share this local-disk failure mode, so they skip this guard.
    """

    if object_storage_backend != "local":
        return None
    if planned_fetch_budget <= 0:
        return None
    if max_response_bytes <= 0:
        raise ValueError("max_response_bytes must be positive")
    if min_free_disk_mib < 0:
        raise ValueError("min_free_disk_mib must be >= 0")
    if disk_safety_multiplier < 0:
        raise ValueError("disk_safety_multiplier must be >= 0")

    root = Path(object_storage_local_root or storage_root).expanduser()
    checked_path = _existing_parent(root)
    usage = shutil.disk_usage(checked_path)
    free_mib = usage.free / _MIB
    estimated_payload_mib = (
        planned_fetch_budget * max_response_bytes * disk_safety_multiplier / _MIB
    )
    required_mib = min_free_disk_mib + estimated_payload_mib
    headroom = WebCorpusDiskHeadroom(
        checked_path=str(checked_path),
        free_mib=free_mib,
        required_mib=required_mib,
        estimated_payload_mib=estimated_payload_mib,
        reserve_mib=min_free_disk_mib,
    )
    if free_mib < required_mib:
        raise WebCorpusStoragePostureError(
            "large web-corpus crawl does not have enough local object-storage "
            "disk headroom: "
            f"free={free_mib:.1f} MiB, required={required_mib:.1f} MiB, "
            f"estimated_payload={estimated_payload_mib:.1f} MiB, "
            f"reserve={min_free_disk_mib:.1f} MiB, path={checked_path}. "
            "Reduce --crawl-pages/--target-successful-fetches/--max-pages, "
            "lower --max-response-bytes, free disk, or use "
            "LODGE_OBJECT_STORAGE_BACKEND=s3 for large crawls."
        )
    return headroom


def _existing_parent(path: Path) -> Path:
    candidate = path
    while not candidate.exists():
        parent = candidate.parent
        if parent == candidate:
            return candidate
        candidate = parent
    return candidate


__all__ = [
    "DEFAULT_WEB_CORPUS_DISK_SAFETY_MULTIPLIER",
    "DEFAULT_WEB_CORPUS_MIN_FREE_DISK_MIB",
    "LARGE_CRAWL_ENCRYPTION_THRESHOLD_PAGES",
    "WebCorpusStoragePostureError",
    "validate_large_crawl_storage_posture",
    "validate_local_crawl_disk_headroom",
]
