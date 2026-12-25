"""Predicted table helpers for admin connector previews."""

from __future__ import annotations

import uuid
from typing import Optional

from sqlmodel import Session, select

from backend.api.admin_connector_preview.contracts import PredictedTable, PreviewRequest
from backend.core.connectors.sources.base import Source
from backend.models.tables.data_tables import DataTable


def _predict_tables(
    source_cls: type[Source], session: Session, body: PreviewRequest, *, project_id: uuid.UUID
) -> Optional[list[PredictedTable]]:
    raw = source_cls.predict_table_names(body.config_json)
    if raw is None:
        return None
    if not raw:
        return []

    rows = session.exec(select(DataTable).where(DataTable.project_id == project_id)).all()
    existing_by_name: dict[str, Optional[uuid.UUID]] = {
        row.display_name: row.connector_config_id for row in rows
    }

    predictions: list[PredictedTable] = []
    for name in raw:
        owner_id = existing_by_name.get(name)
        collide_with = owner_id if owner_id is not None and owner_id != body.connector_id else None
        predictions.append(
            PredictedTable(
                name=name,
                exists=name in existing_by_name,
                would_collide_with_connector_id=collide_with,
            )
        )
    return predictions
