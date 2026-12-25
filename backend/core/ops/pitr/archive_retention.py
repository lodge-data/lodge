"""WAL archive retention checks for PITR readiness.

The core PITR gates prove that Postgres is producing and shipping WAL.
This module answers the cost-control question: will that archive expire
old WAL instead of growing forever?
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

STATUS_OK = "ok"
STATUS_WARNING = "warning"
STATUS_FAILED = "failed"


@dataclass(frozen=True)
class ArchiveRetentionProbe:
    status: str
    value: str | None
    message: str


@dataclass(frozen=True)
class S3ArchiveLocation:
    bucket: str
    prefix: str


def evaluate_archive_retention() -> ArchiveRetentionProbe:
    """Check whether the configured WAL archive has bounded retention.

    Currently only S3/WAL-G destinations can be checked from the API
    container without shelling out to provider-specific tools. Other
    archive types still surface a warning so operators do not mistake
    PITR readiness for retention readiness.
    """

    s3_prefix = os.environ.get("WALG_S3_PREFIX") or os.environ.get("WALE_S3_PREFIX")
    if s3_prefix:
        location = _parse_s3_archive_location(s3_prefix)
        if location is None:
            return ArchiveRetentionProbe(
                status=STATUS_FAILED,
                value="invalid s3 prefix",
                message=(
                    "WAL archive retention cannot be checked because WALG_S3_PREFIX "
                    "is not a valid s3://bucket[/prefix] URI."
                ),
            )
        return _evaluate_s3_archive_retention(location)

    if _has_any_archive_destination():
        return ArchiveRetentionProbe(
            status=STATUS_WARNING,
            value="not checked",
            message=(
                "WAL archive retention was not verified for this archive backend. "
                "Configure provider lifecycle/retention so archived WAL and old "
                "base-backup versions cannot grow without bound."
            ),
        )

    return ArchiveRetentionProbe(
        status=STATUS_WARNING,
        value=None,
        message=(
            "No WAL archive destination is configured, so archive retention could not be checked."
        ),
    )


def _has_any_archive_destination() -> bool:
    names = (
        "WALG_GS_PREFIX",
        "WALG_AZURE_PREFIX",
        "WALG_SWIFT_PREFIX",
        "WALG_FILE_PREFIX",
        "PGBACKREST_REPO1_PATH",
        "PGBACKREST_REPO1_S3_BUCKET",
        "PGBACKREST_REPO1_GCS_BUCKET",
        "PGBACKREST_REPO1_AZURE_CONTAINER",
    )
    return any(os.environ.get(name) for name in names)


def _parse_s3_archive_location(raw: str) -> S3ArchiveLocation | None:
    parsed = urlparse(raw)
    if parsed.scheme != "s3" or not parsed.netloc:
        return None
    prefix = parsed.path.lstrip("/")
    if prefix and not prefix.endswith("/"):
        prefix += "/"
    return S3ArchiveLocation(bucket=parsed.netloc, prefix=prefix)


def _evaluate_s3_archive_retention(location: S3ArchiveLocation) -> ArchiveRetentionProbe:
    try:
        import boto3  # type: ignore[import-not-found]
    except ModuleNotFoundError:
        return ArchiveRetentionProbe(
            status=STATUS_WARNING,
            value="boto3 unavailable",
            message=(
                "WAL archive retention could not be checked because boto3 is not "
                "installed in the API container."
            ),
        )

    client = boto3.client("s3")
    try:
        response = client.get_bucket_lifecycle_configuration(Bucket=location.bucket)
    except Exception as exc:  # noqa: BLE001 - boto3 raises ClientError + transport errors
        code = _error_code(exc)
        if code == "NoSuchLifecycleConfiguration":
            return ArchiveRetentionProbe(
                status=STATUS_WARNING,
                value="not configured",
                message=(
                    "The WAL S3 bucket has no lifecycle configuration. Add an "
                    "Expiration rule for current WAL objects and a "
                    "NoncurrentVersionExpiration rule for versioned archives."
                ),
            )
        return ArchiveRetentionProbe(
            status=STATUS_FAILED,
            value=None,
            message=f"Could not query WAL S3 lifecycle configuration: {code}.",
        )

    matching = [
        rule
        for rule in (response or {}).get("Rules", [])
        if rule.get("Status") == "Enabled" and _rule_covers_prefix(rule, location.prefix)
    ]
    if not matching:
        return ArchiveRetentionProbe(
            status=STATUS_WARNING,
            value="no matching rule",
            message=(
                "The WAL S3 bucket has lifecycle rules, but no Enabled rule covers "
                "the configured WAL archive prefix."
            ),
        )

    has_current_expiration = any(_has_current_expiration(rule) for rule in matching)
    has_noncurrent_expiration = any(_has_noncurrent_version_expiration(rule) for rule in matching)
    if has_current_expiration and has_noncurrent_expiration:
        return ArchiveRetentionProbe(
            status=STATUS_OK,
            value=f"{len(matching)} matching rule(s)",
            message=(
                "WAL S3 archive lifecycle is bounded: an Enabled rule covering the "
                "archive prefix expires current objects and noncurrent versions."
            ),
        )

    missing = []
    if not has_current_expiration:
        missing.append("current-object Expiration")
    if not has_noncurrent_expiration:
        missing.append("NoncurrentVersionExpiration")
    return ArchiveRetentionProbe(
        status=STATUS_WARNING,
        value=f"missing {', '.join(missing)}",
        message=(
            "The WAL S3 archive lifecycle rule is incomplete; add "
            f"{' and '.join(missing)} so WAL storage cannot grow without bound."
        ),
    )


def _rule_covers_prefix(rule: dict[str, Any], archive_prefix: str) -> bool:
    rule_prefix = _rule_prefix(rule)
    if rule_prefix is None:
        return True
    return archive_prefix.startswith(rule_prefix)


def _rule_prefix(rule: dict[str, Any]) -> str | None:
    if "Prefix" in rule:
        return _normalize_prefix(rule.get("Prefix"))
    filter_value = rule.get("Filter") or {}
    if "Prefix" in filter_value:
        return _normalize_prefix(filter_value.get("Prefix"))
    and_value = filter_value.get("And") or {}
    if "Prefix" in and_value:
        return _normalize_prefix(and_value.get("Prefix"))
    if not filter_value:
        return None
    return None


def _normalize_prefix(value: object) -> str:
    prefix = str(value or "")
    if prefix and not prefix.endswith("/"):
        prefix += "/"
    return prefix


def _has_current_expiration(rule: dict[str, Any]) -> bool:
    expiration = rule.get("Expiration")
    if not isinstance(expiration, dict):
        return False
    return "Days" in expiration or "Date" in expiration


def _has_noncurrent_version_expiration(rule: dict[str, Any]) -> bool:
    expiration = rule.get("NoncurrentVersionExpiration")
    if not isinstance(expiration, dict):
        return False
    return "NoncurrentDays" in expiration or "NewerNoncurrentVersions" in expiration


def _error_code(exc: Exception) -> str:
    response = getattr(exc, "response", None)
    if isinstance(response, dict):
        code = response.get("Error", {}).get("Code")
        if code:
            return str(code)
    return type(exc).__name__


__all__ = [
    "ArchiveRetentionProbe",
    "S3ArchiveLocation",
    "evaluate_archive_retention",
]
