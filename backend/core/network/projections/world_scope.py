"""Entity-type membership for the selected network graph layer."""

from __future__ import annotations

import uuid

from sqlmodel import Session, col, select

from backend.core.network.projections.contracts import (
    NETWORK_GRAPH_PROJECTION_EXCLUDED_ENTITY_TYPES,
)
from backend.core.network.projections.layer_scope import GraphLayer, current_graph_layer
from backend.models.knowledge.entities import Entity
from backend.modules.ontology.entity_types.service import list_type_definitions
from backend.modules.ontology.identity_resolution.type_scope import (
    world_view_excluded_entity_types,
)


def effective_excluded_entity_types(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> tuple[str, ...]:
    """Entity-type names excluded from the selected graph projection.

    The always-excluded static set (currently empty; ``derived_*`` handled
    separately as prefixes) unioned with the project's explicitly non-world
    type names. Loaded once per projection build / eligibility derivation and
    bound as an array, so no per-row join to ``entity_type_definitions`` is
    needed. Mirrors resolution's non-world exclusion so what materializes onto
    the graph matches what the resolver treats as world.
    """

    layer = current_graph_layer()
    if layer != GraphLayer.WORLD:
        definitions = list_type_definitions(
            session, tenant_id=tenant_id, project_id=project_id, include_deprecated=False
        )
        strata = {definition.name: definition.stratum or "world" for definition in definitions}
        if layer == GraphLayer.ALL:
            excluded = {
                name for name, stratum in strata.items() if stratum not in {"world", "operational"}
            }
        else:
            # Unknown types retain legacy world membership; they must not leak
            # into a view explicitly requesting operational objects only.
            names = session.exec(
                select(Entity.entity_type)
                .where(
                    col(Entity.project_id) == project_id,
                    col(Entity.tenant_id) == tenant_id,
                    col(Entity.archived_at).is_(None),
                )
                .distinct()
            ).all()
            excluded = {name for name in names if strata.get(name) != "operational"}
        return tuple(sorted(set(NETWORK_GRAPH_PROJECTION_EXCLUDED_ENTITY_TYPES) | excluded))

    non_world = world_view_excluded_entity_types(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
    )
    return tuple(sorted(set(NETWORK_GRAPH_PROJECTION_EXCLUDED_ENTITY_TYPES) | set(non_world)))


__all__ = ["effective_excluded_entity_types"]
