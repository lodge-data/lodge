"""Compare connected tables with the files' most recent completed extraction."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from sqlalchemy import select
from sqlmodel import Session, col

from backend.models.base import utcnow
from backend.models.file_asset import FileAsset
from backend.models.tables.data_tables import DataTable
from backend.modules.assets import AssetKind
from backend.modules.permissions.data_access.record_admission import hidden_ids


def source_sync_states(session: Session, tables: list[DataTable]) -> dict:
    by_project: dict[Any, list[DataTable]] = defaultdict(list)
    for table in tables:
        if table.connector_config_id and table.source_path:
            by_project[table.project_id].append(table)
    result = {}
    for project_id, candidates in by_project.items():
        files = session.execute(
            select(
                col(FileAsset.id),
                col(FileAsset.extra_metadata)["connector_config_id"].astext,
                col(FileAsset.extra_metadata)["source_id"].astext,
                col(FileAsset.extra_metadata)["structured_tables"],
                col(FileAsset.extra_metadata)["structured_tables_synced_at"].astext,
                col(FileAsset.content_hash),
                col(FileAsset.extra_metadata)["structured_tables_content_hash"].astext,
            )
            .where(FileAsset.project_id == project_id)
            .where(col(FileAsset.deleted_at).is_(None))
            .where(col(FileAsset.archived_at).is_(None))
            .where(
                col(FileAsset.extra_metadata)["connector_config_id"].astext.in_(
                    {str(table.connector_config_id) for table in candidates}
                )
            )
            .where(
                col(FileAsset.extra_metadata)["source_id"].astext.in_(
                    {(table.source_path or "").split("#", 1)[0] for table in candidates}
                )
            )
            .order_by(col(FileAsset.updated_at).desc())
        ).all()
        hidden = hidden_ids(session, project_id, AssetKind.FILE, [file[0] for file in files])
        latest: dict[tuple[str, str], Any] = {}
        for file in files:
            if file[0] not in hidden and isinstance(file[3], list):
                latest.setdefault((file[1], file[2]), file)
        for table in candidates:
            matched_file = latest.get(
                (str(table.connector_config_id), (table.source_path or "").split("#", 1)[0])
            )
            if matched_file:
                present = any(
                    item.get("source_path") == table.source_path
                    for item in matched_file[3]
                    if isinstance(item, dict)
                )
                result[table.id] = {
                    "in_latest_sync": present,
                    "source_synced_at": matched_file[4],
                    "extraction_complete": (
                        matched_file[5] == matched_file[6] if matched_file[6] else None
                    ),
                }
    return result


def record_source_table_sync(
    file: FileAsset, tables: list[dict[str, Any]], *, content_hash: str, modified_at: str
) -> None:
    """Record completion with the exact table set, never a partial extraction."""
    file.extra_metadata = {
        **(file.extra_metadata or {}),
        "structured_tables": tables,
        "structured_table_count": len(tables),
        "structured_tables_synced_at": utcnow().isoformat(),
        "structured_tables_content_hash": content_hash,
        "structured_tables_source_modified_at": modified_at,
    }


def assert_sources_present(
    session: Session, tables: list[DataTable], error_cls: type[Exception]
) -> None:
    states = source_sync_states(session, tables)
    for table in tables:
        if states.get(table.id, {}).get("extraction_complete") is False:
            raise error_cls(
                f"{table.display_name!r} has a newer source file awaiting successful extraction. "
                "Sync its source successfully before refreshing the output."
            )
        if states.get(table.id, {}).get("in_latest_sync") is False:
            raise error_cls(
                f"{table.display_name!r} is absent from its source's latest sync. "
                "Update this input to the current source before refreshing the output."
            )
