"""Avatars sourced from an ontology property.

An entity type may name a property holding an image URL -- ``logo_url`` on a
school, ``headshot`` on a person. Every entity of that type then has a picture
without anyone uploading one, which is the difference between a feature people
use for a handful of favourites and one that populates a corpus.

The URL is *not* handed to the browser. It is fetched once, on first view,
through the same SSRF guard the assign-from-URL route uses, and stored like any
other avatar. That keeps three promises: no viewer's address reaches the image
host, a link that later rots does not blank out the asset, and the row records
where the picture came from.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Mapping

import sqlalchemy as sa
from sqlmodel import Session, col, select

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.ontology_property_values import OntologyPropertyValue
from backend.modules.assets.avatars import avatar_serve_url
from backend.modules.assets.types import AssetKind

logger = logging.getLogger(__name__)


def avatar_property_for_types(
    session: Session, project_id: uuid.UUID, type_names: set[str]
) -> dict[str, str]:
    """``entity_type -> property name`` for types that bind one."""
    if not type_names:
        return {}
    rows = session.exec(
        select(EntityTypeDefinition.name, EntityTypeDefinition.avatar_property).where(
            col(EntityTypeDefinition.project_id) == project_id,
            col(EntityTypeDefinition.name).in_(type_names),
            col(EntityTypeDefinition.avatar_property).is_not(None),
        )
    ).all()
    return {name: prop for name, prop in rows if prop}


def bound_image_urls(
    session: Session,
    project_id: uuid.UUID,
    entity_ids: list[uuid.UUID],
    *,
    type_by_entity: Mapping[uuid.UUID, str | None] | None = None,
) -> dict[uuid.UUID, str]:
    """Image URL per entity, for entities whose type binds an avatar property.

    Pass ``type_by_entity`` when the rows are already loaded: a page whose types
    bind nothing then costs a single small read.

    Two indexed reads for the whole page rather than one per row: the types
    that bind a property, then those entities' values for exactly those
    properties.
    """
    if not entity_ids:
        return {}

    if type_by_entity is None:
        type_by_entity = {
            entity_id: entity_type
            for entity_id, entity_type in session.exec(
                select(Entity.id, Entity.entity_type).where(col(Entity.id).in_(entity_ids))
            ).all()
        }
    bindings = avatar_property_for_types(
        session, project_id, {t for t in type_by_entity.values() if t}
    )
    if not bindings:
        return {}

    wanted = {
        (entity_id, bindings[entity_type])
        for entity_id, entity_type in type_by_entity.items()
        if entity_type in bindings
    }
    if not wanted:
        return {}

    rows = session.exec(
        select(
            OntologyPropertyValue.entity_id,
            OntologyPropertyValue.value_text,
            OntologyPropertyValue.raw_text,
        ).where(
            col(OntologyPropertyValue.project_id) == project_id,
            # Matches the partial index on (entity_id, property_name); without
            # it the planner may not prove the predicate through the row
            # comparison and falls back to scanning the project.
            col(OntologyPropertyValue.entity_id).is_not(None),
            sa.tuple_(
                col(OntologyPropertyValue.entity_id),
                col(OntologyPropertyValue.property_name),
            ).in_(list(wanted)),
        )
    ).all()

    resolved: dict[uuid.UUID, str] = {}
    for entity_id, value_text, raw_text in rows:
        # The typed value is the parsed one; raw_text is what the source
        # actually said. Either can hold the URL depending on how the property
        # was declared, so prefer the typed value and fall back.
        candidate = (value_text or raw_text or "").strip()
        if entity_id is not None and candidate.lower().startswith(("http://", "https://")):
            resolved[entity_id] = candidate

    # Fall back to the entity's own properties JSON. Time-series-aggregated
    # tabular mappings defer profile consolidation, so their static property
    # values live on ``entities.properties`` and never reach
    # OntologyPropertyValue -- reading only OPV meant every entity of such a
    # type was silently avatar-less.
    missing = [
        entity_id
        for entity_id, entity_type in type_by_entity.items()
        if entity_type in bindings and entity_id not in resolved
    ]
    if missing:
        prop_rows = session.exec(
            select(Entity.id, Entity.entity_type, Entity.properties).where(
                col(Entity.id).in_(missing)
            )
        ).all()
        for entity_id, entity_type, properties in prop_rows:
            prop = bindings.get(entity_type or "")
            if not prop or not isinstance(properties, dict):
                continue
            candidate = str(properties.get(prop) or "").strip()
            if candidate.lower().startswith(("http://", "https://")):
                resolved[entity_id] = candidate
    return resolved


def add_bound_avatars(
    session: Session,
    project_id: uuid.UUID,
    avatar_map: dict[tuple[str, uuid.UUID], str],
    *,
    type_by_entity: Mapping[uuid.UUID, str | None],
) -> dict[tuple[str, uuid.UUID], str]:
    """``avatar_map`` plus the pictures a type's avatar property still points to.

    A bound picture is stored the first time somebody opens it. A list that only
    knew the stored ones would show it to nobody, and so nobody would open it.
    """
    without = {
        entity_id: entity_type
        for entity_id, entity_type in type_by_entity.items()
        if (AssetKind.ENTITY.value, entity_id) not in avatar_map
    }
    bound = bound_image_urls(session, project_id, list(without), type_by_entity=without)
    return avatar_map | {
        (AssetKind.ENTITY.value, entity_id): avatar_serve_url(AssetKind.ENTITY.value, entity_id)
        for entity_id in bound
    }
