"""Project-extension surface for legacy ``ontology_schemas``.

The active ontology registry is project-scoped. This module keeps
the older project JSONB schema surface readable by resolving it
alongside project-owned type-definition rows.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from typing import Any, Optional

from sqlmodel import Session, col, select

from backend.models.knowledge.entities import OntologySchema
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.models.projects.projects import Project

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ResolvedType:
    """One row of the effective ontology view.

    ``source`` distinguishes ``"project"`` (looked up from the
    project registry) from ``"local"`` (legacy project-local JSONB).
    """

    name: str
    display_name: str
    source: str  # "library" | "local"
    registry_id: Optional[uuid.UUID]  # None when source == "local"
    deprecated: bool
    properties: list[dict[str, Any]]
    extras: dict[str, Any]  # for relationships: from/to/cardinality
    #: How the operator presents the type: its words, icon and color.
    description: Optional[str] = None
    icon: Optional[str] = None
    color: Optional[str] = None


@dataclass(frozen=True)
class EffectiveOntology:
    """Resolved view of a project's ontology registry + local JSONB."""

    project_id: uuid.UUID
    entity_types: list[ResolvedType]
    relationship_types: list[ResolvedType]


def _entity_type_extras(row: EntityTypeDefinition) -> dict[str, Any]:
    """The declarations an app needs alongside the property list: only the
    bindings that are set, so a type with neither stays ``{}``."""

    extras: dict[str, Any] = {}
    if row.geo_binding:
        extras["geo_binding"] = dict(row.geo_binding)
    if row.time_binding:
        extras["time_binding"] = dict(row.time_binding)
    return extras


def _local_text(value: object) -> Optional[str]:
    """A presentation string from a local JSONB type, or ``None`` when absent."""
    return value if isinstance(value, str) and value else None


def effective_ontology(
    session: Session,
    *,
    project: Project,
) -> EffectiveOntology:
    """Resolve the project's effective ontology view.

    Returns referenced project registry types + local JSONB types, with
    a ``source`` tag per entry. Conflict policy: a local type
    whose ``name`` matches a referenced registry type's ``name``
    replaces the registry entry.
    """

    schema = session.scalar(
        select(OntologySchema).where(col(OntologySchema.project_id) == project.id)
    )

    project_entity_rows = session.scalars(
        select(EntityTypeDefinition)
        .where(col(EntityTypeDefinition.project_id) == project.id)
        .order_by(col(EntityTypeDefinition.name), col(EntityTypeDefinition.id))
    ).all()
    library_entities = [
        ResolvedType(
            name=row.name,
            display_name=row.display_name,
            source="project",
            registry_id=row.id,
            deprecated=row.deprecated_at is not None,
            properties=row.properties,
            # How the type declares itself to the map and the clock. An app
            # reading the effective view is the only consumer that cannot
            # reach the type registry directly, and without these it had to
            # guess mappability from property names and could not know what
            # ``render_as`` the operator's own ontology declared.
            extras=_entity_type_extras(row),
            description=row.description or None,
            icon=row.icon,
            color=row.color,
        )
        for row in project_entity_rows
    ]

    # Local entity types (project JSONB).
    local_entities: list[ResolvedType] = []
    for entry in (schema.entity_types if schema is not None else []) or []:
        name = entry.get("name") if isinstance(entry, dict) else None
        if not isinstance(name, str):
            continue
        local_entities.append(
            ResolvedType(
                name=name,
                display_name=entry.get("display_name") or name.title(),
                source="local",
                registry_id=None,
                deprecated=False,
                properties=entry.get("properties", []),
                extras={},
                description=_local_text(entry.get("description")),
                icon=_local_text(entry.get("icon")),
                color=_local_text(entry.get("color")),
            )
        )

    # Conflict resolution: local overrides library on name
    # collision.
    local_entity_names = {r.name for r in local_entities}
    merged_entities = [
        r for r in library_entities if r.name not in local_entity_names
    ] + local_entities
    merged_entities.sort(key=lambda r: r.name)

    # Same shape for relationships, with the relationship-specific extras.
    project_rel_rows = session.scalars(
        select(RelationshipTypeDefinition)
        .where(col(RelationshipTypeDefinition.project_id) == project.id)
        .order_by(col(RelationshipTypeDefinition.name), col(RelationshipTypeDefinition.id))
    ).all()
    library_rels = [
        ResolvedType(
            name=rel_row.name,
            display_name=rel_row.display_name,
            source="project",
            registry_id=rel_row.id,
            deprecated=rel_row.deprecated_at is not None,
            properties=rel_row.properties,
            extras={
                "from_entity_type": rel_row.from_entity_type,
                "to_entity_type": rel_row.to_entity_type,
                "cardinality": rel_row.cardinality,
            },
            description=rel_row.description or None,
        )
        for rel_row in project_rel_rows
    ]

    local_rels: list[ResolvedType] = []
    for entry in (schema.relationship_types if schema is not None else []) or []:
        name = entry.get("name") if isinstance(entry, dict) else None
        if not isinstance(name, str):
            continue
        local_rels.append(
            ResolvedType(
                name=name,
                display_name=entry.get("display_name") or name.title(),
                source="local",
                registry_id=None,
                deprecated=False,
                properties=entry.get("properties", []),
                extras={
                    "from_entity_type": entry.get("from_type")
                    or entry.get("from_entity_type")
                    or "*",
                    "to_entity_type": entry.get("to_type") or entry.get("to_entity_type") or "*",
                    "cardinality": entry.get("cardinality") or "many_to_many",
                },
                description=_local_text(entry.get("description")),
            )
        )

    local_rel_names = {r.name for r in local_rels}
    merged_rels = [r for r in library_rels if r.name not in local_rel_names] + local_rels
    merged_rels.sort(key=lambda r: r.name)

    return EffectiveOntology(
        project_id=project.id,
        entity_types=merged_entities,
        relationship_types=merged_rels,
    )


def effective_ontology_schema(
    session: Session,
    *,
    project_id: uuid.UUID,
) -> OntologySchema | None:
    """Return the effective project ontology in the legacy schema shape.

    LLM extraction/resolution code still consumes ``OntologySchema``-like
    dictionaries. The active registry is now project-scoped rows, so the
    runtime must read the effective project ontology instead of only the
    legacy JSONB schema table.
    """

    project = session.get(Project, project_id)
    if project is None:
        return None
    view = effective_ontology(session, project=project)
    return OntologySchema(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=[
            {
                "name": row.name,
                "display_name": row.display_name,
                "properties": row.properties,
            }
            for row in view.entity_types
            if not row.deprecated
        ],
        relationship_types=[
            {
                "name": row.name,
                "display_name": row.display_name,
                "from_type": row.extras.get("from_entity_type") or "*",
                "to_type": row.extras.get("to_entity_type") or "*",
                "cardinality": row.extras.get("cardinality") or "many_to_many",
                "properties": row.properties,
            }
            for row in view.relationship_types
            if not row.deprecated
        ],
    )


__all__ = [
    "EffectiveOntology",
    "ResolvedType",
    "effective_ontology",
    "effective_ontology_schema",
]
