"""What app code may know about the person viewing it.

Everything here is read as the viewer, inside the app's read scope: their keys
come from ``lodge_viewer_access_keys`` (the grant tables answer only for the
principal the transaction is stamped as), their linked record is read through
the same row-level security as any entity, and a guardian sees the minors they
may consent for. Nothing here lists anyone else's keys or tiles.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.modules.guests.consent import has_active_consent, minors_of
from backend.modules.guests.viewer import AppViewer
from backend.modules.permissions.data_access.viewer_links import stamped_linked_entity_ids
from backend.modules.public_apps.tiles import visible_tiles


@dataclass
class ViewerState:
    keys: list[dict[str, Any]] = field(default_factory=list)
    linked_record: dict[str, Any] | None = None
    #: Every record linked to the viewer, readable or not; callers filter it.
    linked_entity_ids: list[uuid.UUID] = field(default_factory=list)
    dependents: list[dict[str, Any]] = field(default_factory=list)
    tiles: dict[str, bool] = field(default_factory=dict)


def _keys(session: Session, project_id: uuid.UUID) -> list[dict[str, Any]]:
    rows = session.execute(
        text("SELECT * FROM lodge_viewer_access_keys(:project)"), {"project": project_id}
    ).all()
    return [
        {
            "dimension": row.dimension_key,
            "dimension_name": row.dimension_name,
            "kind": row.dimension_kind,
            "value": row.key_value,
            "name": row.key_name,
            "whole_dimension": bool(row.whole_dimension),
        }
        for row in rows
    ]


def _linked_record(session: Session, linked: list[uuid.UUID]) -> dict[str, Any] | None:
    if not linked:
        return None
    entity = session.get(Entity, linked[0])
    # The link is the person's; the record is shown only as far as they may read it.
    return {
        "entity_id": str(linked[0]),
        "entity_type": entity.entity_type if entity is not None else None,
        "name": entity.canonical_name if entity is not None else None,
    }


def viewer_state(
    session: Session,
    viewer: AppViewer,
    *,
    project_id: uuid.UUID,
    declared_tiles: dict[str, list[str]],
) -> ViewerState:
    """Read the viewer's own state. Call inside the app's read scope."""

    keys = _keys(session, project_id)
    linked_ids = stamped_linked_entity_ids(session, project_id)
    linked = _linked_record(session, linked_ids)
    dependents = [
        {
            "guest_id": str(minor.id),
            "name": minor.display_name,
            "relationship": guardianship.relationship,
            "consent_given": has_active_consent(session, minor.id),
        }
        for minor, guardianship in (minors_of(session, viewer.guest_id) if viewer.guest_id else [])
        if minor.is_minor
    ]
    return ViewerState(
        keys=keys,
        linked_record=linked,
        linked_entity_ids=linked_ids,
        dependents=dependents,
        tiles=visible_tiles(
            declared_tiles,
            keys={(item["dimension"], item["value"]) for item in keys if item["value"]},
            whole_dimensions={item["dimension"] for item in keys if item["whole_dimension"]},
            linked=linked is not None,
            signed_in=True,
        ),
    )


__all__ = ["ViewerState", "viewer_state"]
