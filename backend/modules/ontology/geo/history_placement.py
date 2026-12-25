"""Re-place entities after their location history changed.

The hook every observation writer calls once its rows are in, so the static
map shows a new latest known place without waiting for the next bulk pass.
"""

from __future__ import annotations

from collections.abc import Iterable

from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.modules.ontology.geo.bindings import geo_bindings_for_project
from backend.modules.ontology.geo.track_bindings import geo_track_bindings_for_project
from backend.modules.ontology.geo.writer import (
    group_entities_by_type_scope,
    sync_geo_positions_for_entities,
)


def place_entities_from_history(
    session: Session,
    entities: Iterable[Entity],
    *,
    property_names: Iterable[str],
) -> int:
    """Re-place ``entities`` whose written ``property_names`` include a coordinate axis.

    Returns the placement rows changed. A write to any other property costs
    the binding lookups and nothing else; a type that keeps no location
    history costs the lookups and nothing else.
    """

    written = set(property_names)
    changed = 0
    for (project_id, tenant_id, entity_type), rows in group_entities_by_type_scope(
        entities
    ).items():
        track_binding = geo_track_bindings_for_project(
            session, project_id=project_id, tenant_id=tenant_id
        ).get(entity_type)
        if track_binding is None or not (
            written & {track_binding.lat_property, track_binding.lon_property}
        ):
            continue
        binding = geo_bindings_for_project(session, project_id=project_id, tenant_id=tenant_id).get(
            entity_type
        )
        if binding is None:
            continue
        changed += sync_geo_positions_for_entities(
            session,
            rows,
            bindings_by_type={entity_type: binding},
        )
    return changed


__all__ = ["place_entities_from_history"]
