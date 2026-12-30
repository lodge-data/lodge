"""Related-entity panel rows for the operations runtime queue.

One canonical relationship window per object, hydrated through the shared
read-model loader so bundled tabular relationships appear beside stored rows.
"""

from __future__ import annotations

import uuid

from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import branch_scope_clause
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.modules.ontology.operations.query_filters import tenant_filter
from backend.modules.ontology.operations.runtime_models import RuntimeRelatedEntityRead
from backend.modules.ontology.read_models.relationship_hydration import (
    relationships_by_id as load_relationships_by_id,
)
from backend.modules.ontology.read_models.revision import (
    canonical_relationship_rows_for_entities,
)
from backend.modules.ontology.record_rendering import render_entities, render_relationships

RELATED_ENTITIES_PER_OBJECT_LIMIT = 25


def related_entities(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    source_entity_ids: list[uuid.UUID],
    type_by_name: dict[str, EntityTypeDefinition],
    has_active_revision: bool = True,
) -> tuple[dict[uuid.UUID, list[RuntimeRelatedEntityRead]], dict[uuid.UUID, int]]:
    """Neighbour rows per object, read on the caller's governed session.

    Row-level security withholds edges and neighbours the caller cannot read;
    protected values appear only when the caller is cleared for them.
    """
    if not source_entity_ids:
        return {}, {}
    # Overfetch. A neighbour the caller cannot read, and an edge that cannot be
    # hydrated, are both dropped below -- and a drop taken AFTER the page slice
    # spends a page slot on a row nobody sees, so a caller with ten classified
    # neighbours would get fifteen rows and never reach the visible ones behind
    # them. Fetching a bounded multiple lets the page be filled from rows that
    # survive, while keeping the query bounded.
    canonical_rows_by_source, _edge_totals = canonical_relationship_rows_for_entities(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        entity_ids=source_entity_ids,
        limit_per_entity=RELATED_ENTITIES_PER_OBJECT_LIMIT * 2 + 1,
    )
    relationship_ids = [
        row.relationship_id for rows in canonical_rows_by_source.values() for row in rows
    ]
    if not relationship_ids:
        return {}, {}
    relationships_by_id = load_relationships_by_id(
        session, relationship_ids, project_id=project_id, tenant_id=tenant_id
    )

    related_entity_ids = {
        row.canonical_to_entity_id
        if row.canonical_from_entity_id == source_id
        else row.canonical_from_entity_id
        for source_id, rows in canonical_rows_by_source.items()
        for row in rows
        if row.canonical_from_entity_id == source_id or row.canonical_to_entity_id == source_id
    }
    entities_by_id: dict[uuid.UUID, Entity] = {}
    if related_entity_ids:
        entity_stmt = (
            select(Entity)
            .where(col(Entity.id).in_(related_entity_ids))
            .where(Entity.project_id == project_id)
            .where(branch_scope_clause(Entity))
            .where(col(Entity.archived_at).is_(None))
        )
        entity_stmt = tenant_filter(entity_stmt, Entity, tenant_id)
        # The neighbour's IDENTITY is what this panel prints -- its name, its type,
        # its avatar. Row-level security drops a neighbour the caller may not
        # read, so the panel simply does not list it.
        entities_by_id = {row.id: row for row in session.exec(entity_stmt).all()}

    # One read for every entity on the panel, mirroring how the workspace
    # listing batches avatars.
    from backend.modules.assets.avatar_bindings import add_bound_avatars
    from backend.modules.assets.avatars import load_avatar_map

    avatar_map = add_bound_avatars(
        session,
        project_id,
        load_avatar_map(
            session,
            [("entity", entity_id) for entity_id in entities_by_id],
            tenant_id=tenant_id,
        ),
        type_by_entity={row.id: row.entity_type for row in entities_by_id.values()},
    )

    # One batched render each for the panel's neighbours and edges.
    rendered_entities = {
        row["id"]: row
        for row in render_entities(
            session,
            project_id,
            list(entities_by_id.values()),
            foldable_members=None if has_active_revision else {},
        )
    }
    rendered_edges = {
        row["id"]: row
        for row in render_relationships(session, project_id, list(relationships_by_id.values()))
    }

    related: dict[uuid.UUID, list[RuntimeRelatedEntityRead]] = {}
    related_counts: dict[uuid.UUID, int] = {}
    for source_id in source_entity_ids:
        rows = canonical_rows_by_source.get(source_id, [])
        for row in rows:
            if len(related.get(source_id, ())) > RELATED_ENTITIES_PER_OBJECT_LIMIT:
                break
            rel = relationships_by_id.get(row.relationship_id)
            rendered_relationship = rendered_edges.get(row.relationship_id)
            if rel is None or rendered_relationship is None:
                continue
            if row.canonical_from_entity_id == source_id:
                other_entity_id = row.canonical_to_entity_id
                direction = "outgoing"
            elif row.canonical_to_entity_id == source_id:
                other_entity_id = row.canonical_from_entity_id
                direction = "incoming"
            else:
                continue
            other = entities_by_id.get(other_entity_id)
            rendered = rendered_entities.get(other_entity_id)
            if other is None or rendered is None:
                continue
            type_row = type_by_name.get(other.entity_type)
            relationship_properties = rendered_relationship.get("properties")
            entity_type_display_name = (
                type_row.display_name if type_row else other.entity_type.replace("_", " ").title()
            )
            related.setdefault(source_id, []).append(
                RuntimeRelatedEntityRead(
                    relationship_id=rel.id,
                    relationship_type=str(rendered_relationship.get("relationship_type") or ""),
                    direction=direction,
                    entity_id=other.id,
                    entity_type=other.entity_type,
                    entity_type_display_name=entity_type_display_name,
                    entity_type_icon=type_row.icon if type_row else None,
                    entity_stratum=type_row.stratum if type_row else "world",
                    canonical_name=rendered.get("canonical_name"),
                    avatar_url=avatar_map.get(("entity", other.id)),
                    relationship_properties=(
                        relationship_properties if isinstance(relationship_properties, dict) else {}
                    ),
                )
            )
    # Keep one extra visible row to indicate truncation. The edge total can
    # include neighbours this caller cannot see and would leak their existence.
    for source_id, links in related.items():
        related_counts[source_id] = len(links)
        related[source_id] = links[:RELATED_ENTITIES_PER_OBJECT_LIMIT]
    for links in related.values():
        links.sort(
            key=lambda item: (
                item.entity_stratum != "world",
                item.relationship_type,
                item.canonical_name or "",
            )
        )
    return related, related_counts


__all__ = ["RELATED_ENTITIES_PER_OBJECT_LIMIT", "related_entities"]
