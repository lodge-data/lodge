"""Project-local ontology schema rewrites for rename migrations."""

from __future__ import annotations

import uuid

from sqlmodel import Session, col, select

from backend.models.knowledge.entities import OntologySchema


def _rewrite_project_schemas_entity_type(
    session: Session,
    *,
    project_id: uuid.UUID,
    old_name: str,
    new_name: str,
) -> int:
    """Rewrite project-local JSONB entries that name an entity type."""
    project_ids = [project_id]
    if not project_ids:
        return 0
    schemas = list(
        session.scalars(
            select(OntologySchema).where(col(OntologySchema.project_id).in_(project_ids))
        )
    )
    updated = 0
    for schema in schemas:
        changed = False
        new_entity_types = []
        for entry in schema.entity_types or []:
            if isinstance(entry, dict) and entry.get("name") == old_name:
                new_entry = dict(entry)
                new_entry["name"] = new_name
                new_entity_types.append(new_entry)
                changed = True
            else:
                new_entity_types.append(entry)
        new_relationship_types = []
        for entry in schema.relationship_types or []:
            if not isinstance(entry, dict):
                new_relationship_types.append(entry)
                continue
            new_entry = dict(entry)
            ep_changed = False
            if new_entry.get("from_type") == old_name:
                new_entry["from_type"] = new_name
                ep_changed = True
            if new_entry.get("to_type") == old_name:
                new_entry["to_type"] = new_name
                ep_changed = True
            new_relationship_types.append(new_entry)
            if ep_changed:
                changed = True
        if changed:
            schema.entity_types = new_entity_types
            schema.relationship_types = new_relationship_types
            session.add(schema)
            updated += 1
    return updated


def _rewrite_project_schemas_relationship_type(
    session: Session,
    *,
    project_id: uuid.UUID,
    old_name: str,
    new_name: str,
) -> int:
    """Rewrite project-local JSONB entries that name a relationship type."""
    project_ids = [project_id]
    if not project_ids:
        return 0
    schemas = list(
        session.scalars(
            select(OntologySchema).where(col(OntologySchema.project_id).in_(project_ids))
        )
    )
    updated = 0
    for schema in schemas:
        changed = False
        new_relationship_types = []
        for entry in schema.relationship_types or []:
            if isinstance(entry, dict) and entry.get("name") == old_name:
                new_entry = dict(entry)
                new_entry["name"] = new_name
                new_relationship_types.append(new_entry)
                changed = True
            else:
                new_relationship_types.append(entry)
        if changed:
            schema.relationship_types = new_relationship_types
            session.add(schema)
            updated += 1
    return updated
