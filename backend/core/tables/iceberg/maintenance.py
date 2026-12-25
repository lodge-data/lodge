"""Iceberg table maintenance health for Lodge DataTables."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Optional, cast

from backend.config import settings
from backend.models.tables.data_tables import STORAGE_FORMAT_ICEBERG, DataTable

if TYPE_CHECKING:
    from pyiceberg.catalog import Catalog


@dataclass(frozen=True)
class IcebergMaintenanceHealth:
    data_file_count: int
    snapshot_count: int
    total_records: int
    average_records_per_file: float
    needs_data_file_compaction: bool
    needs_snapshot_retention: bool

    @property
    def needs_attention(self) -> bool:
        return self.needs_data_file_compaction or self.needs_snapshot_retention

    def as_dict(self) -> dict[str, object]:
        return {
            "data_file_count": self.data_file_count,
            "snapshot_count": self.snapshot_count,
            "total_records": self.total_records,
            "average_records_per_file": self.average_records_per_file,
            "needs_data_file_compaction": self.needs_data_file_compaction,
            "needs_snapshot_retention": self.needs_snapshot_retention,
            "needs_attention": self.needs_attention,
        }


def inspect_iceberg_maintenance(
    dt: DataTable,
    *,
    catalog: Optional["Catalog"] = None,
    data_file_count_threshold: int | None = None,
    snapshot_count_threshold: int | None = None,
) -> IcebergMaintenanceHealth:
    """Inspect current Iceberg file/snapshot pressure for ``dt``.

    This is intentionally read-only. PyIceberg 0.11 exposes scan planning and
    snapshot ref management, but not a data-file rewrite or snapshot-expiration
    operation. Lodge should surface honest pressure signals and keep write
    batches bounded rather than pretending a full compaction primitive exists.
    """

    if dt.storage_format != STORAGE_FORMAT_ICEBERG:
        return IcebergMaintenanceHealth(
            data_file_count=0,
            snapshot_count=0,
            total_records=int(dt.row_count or 0),
            average_records_per_file=0.0,
            needs_data_file_compaction=False,
            needs_snapshot_retention=False,
        )

    from backend.core.tables.iceberg import get_catalog, table_identifier

    loaded_catalog = catalog or get_catalog()
    table = loaded_catalog.load_table(
        table_identifier(dt.project_id, dt.id, tenant_id=dt.tenant_id)
    )
    data_file_count = sum(1 for _task in table.scan().plan_files())
    snapshots = list(table.snapshots())
    snapshot = table.current_snapshot()
    summary = cast(dict[str, Any], snapshot.summary or {}) if snapshot is not None else {}
    total_records = int((summary or {}).get("total-records") or dt.row_count or 0)
    average_records = total_records / data_file_count if data_file_count else 0.0
    file_threshold = _positive_or_default(
        data_file_count_threshold,
        default=settings.iceberg_data_file_count_attention_threshold,
    )
    snapshot_threshold = _positive_or_default(
        snapshot_count_threshold,
        default=settings.iceberg_snapshot_count_attention_threshold,
    )
    return IcebergMaintenanceHealth(
        data_file_count=data_file_count,
        snapshot_count=len(snapshots),
        total_records=total_records,
        average_records_per_file=average_records,
        needs_data_file_compaction=data_file_count >= file_threshold,
        needs_snapshot_retention=len(snapshots) >= snapshot_threshold,
    )


def _positive_or_default(value: int | None, *, default: int) -> int:
    if value is None:
        return max(1, int(default))
    return max(1, int(value))


__all__ = ["IcebergMaintenanceHealth", "inspect_iceberg_maintenance"]
