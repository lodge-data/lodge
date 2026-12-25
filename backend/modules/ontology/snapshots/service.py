"""Ontology library snapshot service.

Captures one project's ``entity_type_definitions`` +
``relationship_type_definitions`` library state at a moment in
time as a JSONB payload. Append-only — existing snapshots are
immutable.

Manual capture only. Automatic snapshotting on specific changes
(deprecate-then-replace flows, library imports) can layer on top
of ``capture_snapshot`` without changing this surface.
"""

from __future__ import annotations

import logging
import uuid
from datetime import timezone
from typing import Any, Optional

from sqlmodel import Session, col, select

from backend.models.base import utcnow
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.ontology_snapshots import OntologySnapshot
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition

logger = logging.getLogger(__name__)


def _serialize_entity_type(row: EntityTypeDefinition) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "name": row.name,
        "display_name": row.display_name,
        "description": row.description,
        "properties": row.properties,
        "icon": row.icon,
        "color": row.color,
        "deprecated_at": (
            row.deprecated_at.astimezone(timezone.utc).isoformat() if row.deprecated_at else None
        ),
    }


def _serialize_relationship_type(
    row: RelationshipTypeDefinition,
) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "name": row.name,
        "display_name": row.display_name,
        "description": row.description,
        "from_entity_type": row.from_entity_type,
        "to_entity_type": row.to_entity_type,
        "cardinality": row.cardinality,
        "properties": row.properties,
        "deprecated_at": (
            row.deprecated_at.astimezone(timezone.utc).isoformat() if row.deprecated_at else None
        ),
    }


def capture_snapshot(
    session: Session,
    *,
    tenant_id: Optional[uuid.UUID],
    project_id: uuid.UUID,
    label: Optional[str] = None,
    captured_by: Optional[uuid.UUID] = None,
) -> OntologySnapshot:
    """Capture the current state of the project's library as a
    new ``OntologySnapshot`` row.

    Includes deprecated types — the snapshot is the FULL state,
    not just the active set. A snapshot taken before a
    deprecation rollout can be diffed afterward to confirm the
    intended changes landed.

    Returns the newly-created row (caller commits)."""

    # Both queries scope to the requested tenant (NULL or
    # specific UUID) so a NULL-tenant snapshot doesn't see real
    # tenants' types and vice versa.
    entity_stmt = select(EntityTypeDefinition).order_by(col(EntityTypeDefinition.name))
    rel_stmt = select(RelationshipTypeDefinition).order_by(col(RelationshipTypeDefinition.name))
    if tenant_id is None:
        entity_stmt = entity_stmt.where(col(EntityTypeDefinition.tenant_id).is_(None))
        rel_stmt = rel_stmt.where(col(RelationshipTypeDefinition.tenant_id).is_(None))
    else:
        entity_stmt = entity_stmt.where(col(EntityTypeDefinition.tenant_id) == tenant_id)
        rel_stmt = rel_stmt.where(col(RelationshipTypeDefinition.tenant_id) == tenant_id)
    entity_stmt = entity_stmt.where(col(EntityTypeDefinition.project_id) == project_id)
    rel_stmt = rel_stmt.where(col(RelationshipTypeDefinition.project_id) == project_id)

    entity_rows = list(session.scalars(entity_stmt))
    rel_rows = list(session.scalars(rel_stmt))

    payload = {
        "entity_types": [_serialize_entity_type(r) for r in entity_rows],
        "relationship_types": [_serialize_relationship_type(r) for r in rel_rows],
    }

    snap = OntologySnapshot(
        tenant_id=tenant_id,
        project_id=project_id,
        label=label,
        snapshot=payload,
        entity_type_count=len(entity_rows),
        relationship_type_count=len(rel_rows),
        captured_at=utcnow(),
        captured_by=captured_by,
    )
    session.add(snap)
    session.flush()
    return snap


def get_snapshot(session: Session, snapshot_id: uuid.UUID) -> Optional[OntologySnapshot]:
    """Fetch by id. Returns ``None`` when not found. Caller is
    responsible for tenant-ownership checks at the endpoint
    layer (same anti-enumeration pattern used elsewhere — 404
    on cross-tenant access)."""
    return session.get(OntologySnapshot, snapshot_id)


def list_snapshots(
    session: Session,
    *,
    tenant_id: Optional[uuid.UUID],
    project_id: uuid.UUID,
    limit: int = 50,
) -> list[OntologySnapshot]:
    """List newest-first per project. Limit clamped at 200 to
    bound response size — admin UIs paginate with an explicit
    cursor."""
    bounded = max(1, min(limit, 200))
    stmt = select(OntologySnapshot)
    if tenant_id is None:
        stmt = stmt.where(col(OntologySnapshot.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(OntologySnapshot.tenant_id) == tenant_id)
    stmt = stmt.where(col(OntologySnapshot.project_id) == project_id)
    stmt = stmt.order_by(col(OntologySnapshot.captured_at).desc()).limit(bounded)
    return list(session.scalars(stmt))


def delete_snapshot(session: Session, snapshot_id: uuid.UUID) -> bool:
    """Hard delete. Snapshots are append-only as a contract,
    but operators occasionally need to delete one (e.g. test
    snapshot taken in error). Returns True on success, False
    when not found."""
    row = session.get(OntologySnapshot, snapshot_id)
    if row is None:
        return False
    session.delete(row)
    session.flush()
    return True


__all__ = [
    "capture_snapshot",
    "delete_snapshot",
    "get_snapshot",
    "list_snapshots",
]
