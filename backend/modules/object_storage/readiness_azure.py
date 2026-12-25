"""Read-only Azure Blob readiness evaluation."""

from __future__ import annotations

from datetime import datetime

from backend.config import Settings
from backend.modules.object_storage.azure import AzureBlobBackend
from backend.modules.object_storage.readiness_models import (
    STATUS_ADVISORY,
    STATUS_FAILED,
    STATUS_OK,
    ObjectStorageGate,
    ObjectStorageReadiness,
)


def evaluate_azure_readiness(
    container: str,
    settings: Settings,
    now: datetime,
) -> ObjectStorageReadiness:
    """Verify data-plane access without broad management permissions."""
    try:
        backend = AzureBlobBackend(
            account_url=settings.object_storage_azure_account_url or None,
            container=container,
            connection_string=settings.object_storage_azure_connection_string or None,
        )
        backend.check_read_access()
        access_gate = ObjectStorageGate(
            name="container_access",
            status=STATUS_OK,
            value=container,
            message="Azure Blob container is reachable with the configured identity.",
        )
    except Exception as exc:  # noqa: BLE001 - readiness must never raise
        access_gate = ObjectStorageGate(
            name="container_access",
            status=STATUS_FAILED,
            value=container,
            message=f"could not access Azure Blob container: {type(exc).__name__}",
        )

    management_advisory = (
        "Not inspected with Lodge's least-privilege data-plane identity. Verify this "
        "storage-account setting in Azure Policy or the Azure portal."
    )
    gates = [
        access_gate,
        ObjectStorageGate(
            name="default_encryption",
            status=STATUS_OK,
            value="Azure Storage service encryption",
            message="Azure Storage encrypts blob data at rest by default.",
        ),
        *[
            ObjectStorageGate(
                name=name,
                status=STATUS_ADVISORY,
                value="not inspected",
                message=management_advisory,
            )
            for name in ("versioning", "replication", "lifecycle")
        ],
    ]
    return ObjectStorageReadiness(
        backend_type="azure",
        bucket=container,
        checked_at=now,
        ready=access_gate.status == STATUS_OK,
        gates=gates,
    )


__all__ = ["evaluate_azure_readiness"]
