"""Turn a stored spreadsheet or CSV file into project tables linked to the file."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from hashlib import sha256
from typing import Any

from sqlmodel import col, select

from backend.models.assets.edges import AssetEdge, EmitterEnvelope
from backend.modules.assets import AssetKind
from backend.modules.lineage import record_edge

logger = logging.getLogger(__name__)


class TablePromotionError(ValueError):
    """The file's bytes could not become tables; the message says why."""


@dataclass(frozen=True)
class PromotedTable:
    """One table a file produced."""

    id: uuid.UUID
    name: str
    sheet_name: str | None
    row_count: int
    #: Whether this call made the table; False when the file already had it.
    created: bool


def _table_hash(data: bytes, suffix: str | None) -> str:
    """Deterministic per-table idempotency hash."""
    if not suffix:
        return sha256(data).hexdigest()
    return sha256(data + b"\x00" + suffix.encode("utf-8")).hexdigest()


def promote_file_to_tables(
    *,
    session_factory: Callable[[], Any],
    project_id: uuid.UUID,
    file_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    tenant_id: uuid.UUID | None,
    filename: str,
    data: bytes,
    emitter: EmitterEnvelope,
) -> list[PromotedTable]:
    """Materialize the file's bytes as DataTables and link them to the File.

    Repeating it for the same bytes returns the tables that already exist.
    """
    from backend.core.ingestion.structured_tables import parse_file_tables
    from backend.core.tables.ingestion.core import create_table_from_dataframe
    from backend.core.tables.producers import UPLOAD_PRODUCER_KIND

    try:
        parsed_tables = parse_file_tables(data, filename)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Promotion parse failed for %s: %s", file_id, exc)
        raise TablePromotionError(f"Could not parse file: {type(exc).__name__}") from None
    if not parsed_tables:
        raise TablePromotionError("No materializable tables found")

    promoted: list[PromotedTable] = []
    with session_factory() as session:
        already_linked: set[uuid.UUID] = set(
            session.exec(
                select(AssetEdge.downstream_id).where(
                    col(AssetEdge.upstream_kind) == AssetKind.FILE.value,
                    col(AssetEdge.upstream_id) == file_id,
                    col(AssetEdge.downstream_kind) == AssetKind.DATATABLE.value,
                    col(AssetEdge.edge_type) == "produces",
                )
            ).all()
        )
        for parsed in parsed_tables:
            try:
                table = create_table_from_dataframe(
                    session=session,
                    project_id=project_id,
                    display_name=parsed.display_name,
                    df=parsed.dataframe,
                    source_filename=parsed.source_filename,
                    content_hash=_table_hash(data, parsed.source_path_suffix),
                    # A person uploaded this file, so its tables take a newer
                    # upload of the same file as their next version.
                    producer_kind=UPLOAD_PRODUCER_KIND,
                )
            except Exception as exc:  # noqa: BLE001
                session.rollback()
                logger.warning(
                    "Promotion create_table failed for file=%s sheet=%s: %s",
                    file_id,
                    parsed.sheet_name,
                    exc,
                )
                raise TablePromotionError(f"Table creation failed: {type(exc).__name__}") from None
            record_edge(
                session,
                upstream_kind=AssetKind.FILE,
                upstream_id=file_id,
                downstream_kind=AssetKind.DATATABLE,
                downstream_id=table.id,
                edge_type="produces",
                edge_metadata={
                    "kind": "structured_table_extraction",
                    "source": "file_promotion",
                    "source_filename": filename,
                    "sheet_name": parsed.sheet_name,
                    "sheet_index": parsed.sheet_index,
                    "table_index": parsed.table_index,
                    "table_count": parsed.table_count,
                },
                downstream_locator={"table_index": parsed.table_index},
                tenant_id=tenant_id,
                created_by=actor_id,
                emitter=emitter,
            )
            session.commit()
            promoted.append(
                PromotedTable(
                    id=table.id,
                    name=table.display_name,
                    sheet_name=parsed.sheet_name,
                    row_count=int(table.row_count or 0),
                    created=table.id not in already_linked,
                )
            )
    return promoted
