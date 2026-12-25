"""Physical tenant storage includes uploaded objects and Iceberg snapshots."""

from uuid import UUID

from backend.config import settings
from backend.modules.object_storage.base import ObjectStorageBackend, StorageUsage


def tenant_storage_usage(
    backend: ObjectStorageBackend, tenant_id: UUID, *, complete: bool = False
) -> StorageUsage:
    """Read an unscoped physical backend; include retained warehouse versions.

    ``complete=True`` lists every object (sampler, capacity admission); the
    default may stop at a backend's display cap.
    """
    warehouse = (settings.iceberg_warehouse_prefix or "iceberg").strip("/")
    samples = [
        backend.usage_for_prefix(f"tenants/{tenant_id}/", complete=complete),
        backend.usage_for_prefix(f"{warehouse}/t_{tenant_id.hex}__", complete=complete),
    ]
    return StorageUsage(
        backend_type=samples[0].backend_type,
        total_bytes=sum(sample.total_bytes for sample in samples),
        object_count=sum(sample.object_count for sample in samples),
        reserved_keys_excluded=sum(sample.reserved_keys_excluded for sample in samples),
        truncated=any(sample.truncated for sample in samples),
    )
