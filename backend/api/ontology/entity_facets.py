"""Access-safe entity facet response construction.

Type counts and property facets are aggregates: they count only records the
caller can read (row-level security) and the ``aggregate`` operation admits.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session

from backend.modules.ontology.entity_type_vocabulary import readable_entity_type_names
from backend.modules.ontology.entity_types import list_type_definitions
from backend.modules.ontology.property_values.facets import (
    project_property_facet_schema,
    project_property_facets,
)
from backend.modules.ontology.read_model_entities import (
    active_entity_aggregates_by_type,
    project_tenant_id,
)


def build_entity_facets(
    session: Session,
    *,
    project_id: uuid.UUID,
    include_all: bool,
    top_values_limit: int = 10,
    include_property_stats: bool = True,
    include_properties: bool = True,
    property_keys: tuple[str, ...] | None = None,
    include_entity_types: bool = True,
    include_type_counts: bool = True,
) -> dict[str, Any]:
    tenant_id = project_tenant_id(session, project_id)
    type_aggregates = (
        active_entity_aggregates_by_type(
            session,
            project_id=project_id,
            tenant_id=tenant_id,
            world_only=not include_all,
        )
        if include_entity_types and include_type_counts
        else {}
    )
    type_names = (
        sorted(type_aggregates, key=lambda name: -type_aggregates[name].count)
        if include_type_counts or not include_entity_types
        else readable_entity_type_names(
            session, project_id=project_id, tenant_id=tenant_id, world_only=not include_all
        )
    )
    facets: dict[str, Any] = {"filterable_properties": [], "filter_format": ""}
    if include_properties:
        facets = (
            project_property_facets(
                session,
                project_id,
                top_values_limit=top_values_limit,
                property_keys=property_keys,
            )
            if include_property_stats
            else project_property_facet_schema(session, project_id)
        )
    types = (
        {
            row.name: row
            for row in list_type_definitions(session, tenant_id=tenant_id, project_id=project_id)
        }
        if type_names
        else {}
    )
    entity_types = []
    for name in type_names:
        aggregate = type_aggregates.get(name)
        entity_types.append(
            {
                "name": name,
                "count": aggregate.count if aggregate is not None else None,
                "display_name": types[name].display_name if name in types else None,
                "icon": types[name].icon if name in types else None,
                "color": types[name].color if name in types else None,
                "latest_at": (
                    aggregate.latest_at.isoformat()
                    if aggregate is not None and aggregate.latest_at is not None
                    else None
                ),
            }
        )
    return {
        "entity_types": entity_types,
        **facets,
    }


__all__ = ["build_entity_facets"]
