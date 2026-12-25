"""Attach bounded canonical relationships to an already-governed entity page."""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session

from backend.modules.ontology.read_models.entity_windows import (
    RelationshipReadModelWindow,
    relationship_read_model_windows_for_entities,
)


def attach_page_relationships(
    session: Session,
    *,
    rows: list[dict[str, Any]],
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    limit: int,
) -> None:
    """One shared relationship query, never one query for every page row.

    The canonical relationship reader applies row-level security to edges and
    endpoints, the operation's requirements (``embed`` for a public read) and
    branch membership. Windows expose overflow explicitly.
    """
    if not rows or not limit:
        return
    windows = relationship_read_model_windows_for_entities(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        entity_ids=[uuid.UUID(str(row["id"])) for row in rows],
        limit_per_entity=limit,
        view="summary",
    )
    empty = RelationshipReadModelWindow(rows=[], limit=limit, has_more=False, total=0)
    for row in rows:
        window = windows.get(uuid.UUID(str(row["id"])), empty)
        row["relationships"] = window.rows
        row["relationships_window"] = window.meta()
