"""Object-storage DR readiness probe.

The Postgres PITR-readiness probe reports whether Postgres is
configured for point-in-time recovery; this module mirrors that
pattern for the object-storage backend. The questions an
operator wants answered before an incident:

1. **Versioning** — can I recover from an accidental delete?
   ``get_bucket_versioning`` should return ``Status=Enabled``.
2. **Replication** — does the bucket have a replication rule that
   actually copies objects to another region or bucket? Configured
   but ``Status=Disabled`` is worse than no rule (the operator
   thinks they're protected when they aren't).
3. **Lifecycle** — without a noncurrent-version expiration rule,
   versioned buckets accumulate orphaned versions until the
   storage cost outpaces value. The probe reports whether *any*
   lifecycle config is set; tuning is operator territory.
4. **Encryption-at-rest** — bucket-level default encryption
   protects objects even when ``LODGE_OBJECT_STORAGE_ENCRYPTION_KEY``
   is empty. Reported separately because Lodge's own encrypting
   wrapper handles app-layer encryption; the bucket-level setting
   is belt-and-suspenders.

Each gate has three possible states:

- ``ok``: the gate passed, configuration is healthy.
- ``advisory``: the configuration is missing but Lodge does not
  require it. A single-region deployment with no replication is
  deliberate; we surface it as advice, not failure.
- ``failed``: the configuration is *broken* (e.g. replication rule
  exists but is Disabled, lifecycle returned an unexpected error).
- ``not_applicable``: the local-FS backend has no S3 concept of
  these gates. Reported so operators see explicitly that the
  question doesn't apply, instead of a misleading ``ok``.

The probe is read-only: every call is one or four ``s3:GetBucket*``
API calls, each rate-limited by S3 to ~3500 RPS. Total roundtrip
on a healthy bucket is sub-second. Safe to call from the admin UI
on every page render.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Optional

from backend.config import Settings
from backend.config import settings as _default_settings
from backend.modules.object_storage.readiness_models import (
    STATUS_ADVISORY,
    STATUS_FAILED,
    STATUS_NOT_APPLICABLE,
    STATUS_OK,
    ObjectStorageGate,
    ObjectStorageReadiness,
)

logger = logging.getLogger(__name__)

def _local_gates(now: datetime) -> ObjectStorageReadiness:
    """Local-FS backend reports every S3-shaped gate as
    not_applicable so operators see at a glance that the question
    doesn't apply to their deployment."""
    msg = (
        "Local filesystem backend; bucket versioning / replication / lifecycle "
        "are S3-only concerns. For DR durability beyond a single host, "
        "switch to LODGE_OBJECT_STORAGE_BACKEND=s3 with versioning + "
        "cross-region replication enabled — see docs/operating.md."
    )
    gates = [
        ObjectStorageGate(name=name, status=STATUS_NOT_APPLICABLE, value=None, message=msg)
        for name in ("versioning", "replication", "lifecycle", "default_encryption")
    ]
    return ObjectStorageReadiness(
        backend_type="local",
        bucket=None,
        checked_at=now,
        ready=True,
        gates=gates,
    )


def _gate_versioning(s3_client, bucket: str) -> ObjectStorageGate:
    try:
        resp = s3_client.get_bucket_versioning(Bucket=bucket)
    except Exception as exc:  # noqa: BLE001 — boto3 raises ClientError + others
        return ObjectStorageGate(
            name="versioning",
            status=STATUS_FAILED,
            value=None,
            message=f"could not query versioning: {type(exc).__name__}",
        )
    status = (resp or {}).get("Status") or "Suspended"
    if status == "Enabled":
        return ObjectStorageGate(
            name="versioning",
            status=STATUS_OK,
            value="Enabled",
            message=(
                "Bucket versioning is enabled; accidental deletes can be "
                "recovered from prior versions."
            ),
        )
    return ObjectStorageGate(
        name="versioning",
        status=STATUS_ADVISORY,
        value=status,
        message=(
            f"Bucket versioning is {status!r}. Without versioning, an "
            "overwrite or delete is unrecoverable. Enable via "
            "`aws s3api put-bucket-versioning --versioning-configuration "
            "Status=Enabled`."
        ),
    )


def _gate_replication(s3_client, bucket: str) -> ObjectStorageGate:
    try:
        resp = s3_client.get_bucket_replication(Bucket=bucket)
    except Exception as exc:  # noqa: BLE001
        # ``ReplicationConfigurationNotFoundError`` is the documented
        # signal for "no replication is configured" — that's
        # advisory, not failed. Any other error is a real failure
        # (permission, transient, etc.).
        code = _error_code(exc)
        if code in {
            "ReplicationConfigurationNotFoundError",
            "ReplicationConfigurationNotFound",
        }:
            return ObjectStorageGate(
                name="replication",
                status=STATUS_ADVISORY,
                value="not configured",
                message=(
                    "No replication rule is configured. Single-region "
                    "deployments may accept this; cross-region durability "
                    "requires a replication rule. See docs/operating.md."
                ),
            )
        return ObjectStorageGate(
            name="replication",
            status=STATUS_FAILED,
            value=None,
            message=f"could not query replication: {code}",
        )

    rules = (resp or {}).get("ReplicationConfiguration", {}).get("Rules") or []
    if not rules:
        return ObjectStorageGate(
            name="replication",
            status=STATUS_ADVISORY,
            value="empty rule set",
            message=(
                "Replication configuration exists but has no rules. "
                "Add a rule with Status=Enabled to actually copy "
                "objects."
            ),
        )

    enabled = [r for r in rules if r.get("Status") == "Enabled"]
    if enabled:
        return ObjectStorageGate(
            name="replication",
            status=STATUS_OK,
            value=f"{len(enabled)} enabled rule(s)",
            message=(
                f"{len(enabled)} replication rule(s) are Enabled. New "
                "objects will be copied to the configured destination."
            ),
        )

    # All rules disabled is the dangerous state — operator may
    # think they're protected when nothing is being copied.
    return ObjectStorageGate(
        name="replication",
        status=STATUS_FAILED,
        value=f"{len(rules)} disabled rule(s)",
        message=(
            "Replication rules exist but every one is Disabled. "
            "Re-enable via "
            "`aws s3api put-bucket-replication`, or remove the rules so "
            "the gate doesn't masquerade as configured."
        ),
    )


def _gate_lifecycle(s3_client, bucket: str) -> ObjectStorageGate:
    try:
        resp = s3_client.get_bucket_lifecycle_configuration(Bucket=bucket)
    except Exception as exc:  # noqa: BLE001
        code = _error_code(exc)
        if code in {
            "NoSuchLifecycleConfiguration",
        }:
            return ObjectStorageGate(
                name="lifecycle",
                status=STATUS_ADVISORY,
                value="not configured",
                message=(
                    "No lifecycle rules. Versioned buckets accumulate "
                    "noncurrent versions indefinitely without "
                    "expiration; consider a "
                    "`NoncurrentVersionExpiration` rule (e.g. 30 days)."
                ),
            )
        return ObjectStorageGate(
            name="lifecycle",
            status=STATUS_FAILED,
            value=None,
            message=f"could not query lifecycle: {code}",
        )

    rules = (resp or {}).get("Rules") or []
    if not rules:
        return ObjectStorageGate(
            name="lifecycle",
            status=STATUS_ADVISORY,
            value="empty rule set",
            message="Lifecycle returned but has no rules.",
        )
    return ObjectStorageGate(
        name="lifecycle",
        status=STATUS_OK,
        value=f"{len(rules)} rule(s)",
        message=f"{len(rules)} lifecycle rule(s) configured.",
    )


def _gate_default_encryption(s3_client, bucket: str) -> ObjectStorageGate:
    try:
        resp = s3_client.get_bucket_encryption(Bucket=bucket)
    except Exception as exc:  # noqa: BLE001
        code = _error_code(exc)
        if code == "ServerSideEncryptionConfigurationNotFoundError":
            return ObjectStorageGate(
                name="default_encryption",
                status=STATUS_ADVISORY,
                value="not configured",
                message=(
                    "Bucket-level default encryption is not set. Lodge's "
                    "app-layer encryption (when LODGE_OBJECT_STORAGE_ENCRYPTION_KEY "
                    "is set) protects objects regardless; bucket-level "
                    "encryption is belt-and-suspenders."
                ),
            )
        return ObjectStorageGate(
            name="default_encryption",
            status=STATUS_FAILED,
            value=None,
            message=f"could not query default encryption: {code}",
        )

    rules = (resp or {}).get("ServerSideEncryptionConfiguration", {}).get("Rules") or []
    algorithms = []
    for r in rules:
        applied = r.get("ApplyServerSideEncryptionByDefault", {})
        algo = applied.get("SSEAlgorithm")
        if algo:
            algorithms.append(algo)
    if algorithms:
        return ObjectStorageGate(
            name="default_encryption",
            status=STATUS_OK,
            value=", ".join(sorted(set(algorithms))),
            message=(
                "Bucket-level default encryption is configured. "
                "All new objects are encrypted at rest by S3."
            ),
        )
    return ObjectStorageGate(
        name="default_encryption",
        status=STATUS_ADVISORY,
        value="rule with no algorithm",
        message="Encryption configuration present but no algorithm rule found.",
    )


def _error_code(exc: Exception) -> str:
    """Extract the short S3 error code from a boto3 ClientError. Falls
    back to the exception type name so the readiness output never
    leaks raw SDK strings."""
    response = getattr(exc, "response", None) or {}
    code = response.get("Error", {}).get("Code", "")
    return str(code) or type(exc).__name__


def _evaluate_s3(bucket: str, settings: Settings, now: datetime) -> ObjectStorageReadiness:
    try:
        import boto3  # type: ignore[import-not-found]
    except ImportError:
        return ObjectStorageReadiness(
            backend_type="s3",
            bucket=bucket,
            checked_at=now,
            ready=False,
            gates=[
                ObjectStorageGate(
                    name="boto3_available",
                    status=STATUS_FAILED,
                    value=None,
                    message=(
                        "boto3 is not installed in the api container. "
                        "S3 backend cannot probe readiness without it."
                    ),
                )
            ],
        )

    s3_client = boto3.client(
        "s3",
        region_name=settings.object_storage_s3_region or None,
        endpoint_url=settings.object_storage_s3_endpoint_url or None,
        aws_access_key_id=settings.object_storage_s3_access_key_id or None,
        aws_secret_access_key=settings.object_storage_s3_secret_access_key or None,
    )

    gates = [
        _gate_versioning(s3_client, bucket),
        _gate_replication(s3_client, bucket),
        _gate_lifecycle(s3_client, bucket),
        _gate_default_encryption(s3_client, bucket),
    ]
    ready = all(g.status != STATUS_FAILED for g in gates)
    return ObjectStorageReadiness(
        backend_type="s3",
        bucket=bucket,
        checked_at=now,
        ready=ready,
        gates=gates,
    )


def evaluate_object_storage_readiness(
    settings: Optional[Settings] = None,
) -> ObjectStorageReadiness:
    """Run every object-storage readiness gate and return per-gate
    status.

    Backend-aware: local-FS reports every gate as ``not_applicable``
    so operators see explicitly that the S3-only durability concerns
    don't apply. Read-only — no writes, no probe objects, just
    ``s3:GetBucket*`` API calls on the configured bucket.
    """
    cfg = settings or _default_settings
    now = datetime.now(timezone.utc)
    backend = cfg.object_storage_backend

    if backend == "local":
        return _local_gates(now)

    if backend not in {"s3", "azure"}:
        # Should not happen given the factory's startup-time
        # validation, but report defensively rather than crash.
        return ObjectStorageReadiness(
            backend_type=backend,
            bucket=None,
            checked_at=now,
            ready=False,
            gates=[
                ObjectStorageGate(
                    name="backend_supported",
                    status=STATUS_FAILED,
                    value=backend,
                    message=(
                        f"unknown object_storage_backend {backend!r}; expected "
                        "'local', 's3', or 'azure'"
                    ),
                )
            ],
        )

    if backend == "azure":
        from backend.modules.object_storage.readiness_azure import evaluate_azure_readiness

        container = cfg.object_storage_azure_container
        if not container:
            return ObjectStorageReadiness(
                backend_type="azure",
                bucket=None,
                checked_at=now,
                ready=False,
                gates=[
                    ObjectStorageGate(
                        name="container_configured",
                        status=STATUS_FAILED,
                        value=None,
                        message=(
                            "Azure backend selected but "
                            "LODGE_OBJECT_STORAGE_AZURE_CONTAINER is empty."
                        ),
                    )
                ],
            )
        return evaluate_azure_readiness(container, cfg, now)

    bucket = cfg.object_storage_s3_bucket
    if not bucket:
        return ObjectStorageReadiness(
            backend_type="s3",
            bucket=None,
            checked_at=now,
            ready=False,
            gates=[
                ObjectStorageGate(
                    name="bucket_configured",
                    status=STATUS_FAILED,
                    value=None,
                    message=(
                        "S3 backend selected but LODGE_OBJECT_STORAGE_S3_BUCKET "
                        "is empty; readiness gates cannot run."
                    ),
                )
            ],
        )

    return _evaluate_s3(bucket, cfg, now)


__all__ = [
    "ObjectStorageGate",
    "ObjectStorageReadiness",
    "STATUS_ADVISORY",
    "STATUS_FAILED",
    "STATUS_NOT_APPLICABLE",
    "STATUS_OK",
    "evaluate_object_storage_readiness",
]
