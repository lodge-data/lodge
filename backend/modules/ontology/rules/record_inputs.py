"""Automation inputs taken from the object itself, or from one linked to it.

``{"record": "id"}`` or ``{"record": "name"}`` is the object the automation fired on.
``{"linked": {"relationship": "...", "property": "email"}}`` follows one relationship and
reads a property there, or its ID or name with ``record`` in place of ``property``. An object
with several links of that type gives the one linked last. Everything is read as the
automation's owner, so a value they cannot see is refused, never sent.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from sqlmodel import Session, col, or_, select

from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.modules.ontology.operations.protected_values import effect_properties

RECORD_FIELDS = ("id", "name")
_LINK_KEYS = {"relationship", "property", "record", "direction"}


class LinkMissing(LookupError):
    """The object has no link of the type an input reads."""


def binding_problem(binding: dict[str, Any]) -> str | None:
    """What is wrong with a ``record`` or ``linked`` input, or None."""
    if "record" in binding:
        return None if binding["record"] in RECORD_FIELDS else "record must be id or name"
    link = binding["linked"]
    if not isinstance(link, dict) or set(link) - _LINK_KEYS:
        return f"linked takes {', '.join(sorted(_LINK_KEYS))}"
    if not isinstance(link.get("relationship"), str) or not link["relationship"].strip():
        return "linked needs the name of a relationship"
    if link.get("direction", "out") not in ("out", "in"):
        return "linked.direction must be out or in"
    if ("property" in link) == ("record" in link):
        return "linked needs either a property or a record field"
    if "record" in link and link["record"] not in RECORD_FIELDS:
        return "linked.record must be id or name"
    if "property" in link and (
        not isinstance(link["property"], str) or not link["property"].strip()
    ):
        return "linked.property must be the name of a property"
    return None


def record_input(session: Session, entity: Entity, binding: dict[str, Any]) -> Any:
    if "record" in binding:
        return _field(entity, binding["record"])
    link = binding["linked"]
    other = _linked(session, entity, link["relationship"], link.get("direction", "out"))
    if other is None:
        raise LinkMissing(f"nothing is linked by {link['relationship']}")
    if "record" in link:
        return _field(other, link["record"])
    return effect_properties(session, other, {link["property"]}).get(link["property"])


def _field(entity: Entity, name: str) -> str:
    return str(entity.id) if name == "id" else entity.canonical_name


def _linked(session: Session, entity: Entity, relationship: str, direction: str) -> Entity | None:
    here, there = (
        (EntityRelationship.from_entity_id, EntityRelationship.to_entity_id)
        if direction == "out"
        else (EntityRelationship.to_entity_id, EntityRelationship.from_entity_id)
    )
    now = datetime.now(timezone.utc)
    found: uuid.UUID | None = session.exec(
        select(there)
        .join(Entity, col(Entity.id) == col(there))
        .where(
            EntityRelationship.project_id == entity.project_id,
            EntityRelationship.relationship_type == relationship,
            col(here) == entity.id,
            col(EntityRelationship.review_status).in_(("accepted", "manual_asserted")),
            or_(
                col(EntityRelationship.valid_to).is_(None), col(EntityRelationship.valid_to) >= now
            ),
            col(Entity.archived_at).is_(None),
        )
        .order_by(col(EntityRelationship.created_at).desc(), col(EntityRelationship.id).desc())
        .limit(1)
    ).first()
    return session.get(Entity, found) if found else None


__all__ = ["RECORD_FIELDS", "LinkMissing", "binding_problem", "record_input"]
