"""Latest known place per entity, from location history.

A type that declares ``geo_track_binding`` keeps its coordinates as dated
observations rather than properties, so the property bag the placement
writer reads has nothing for the static ``geo_binding`` to resolve. This is
the read that fills it. Read-only: the writer imports it, and the hook that
places after an observation write lives in ``history_placement``.

Only native observations are read. An entity whose history lives in a
DataTable is named in ``datatable_backed`` so the writer keeps reporting
``missing_property`` for it rather than claiming it has no location on
record while its track is drawn on the same map.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime

from sqlmodel import Session

from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import GEO_BINDING_KIND_LAT_LON
from backend.modules.ontology.geo.bindings import GeoBinding
from backend.modules.ontology.geo.track_bindings import GeoTrackBinding
from backend.modules.ontology.timeseries.native_geo_series import latest_native_positions
from backend.modules.ontology.timeseries.source_refs import datatable_backed_entity_ids


@dataclass(frozen=True)
class GeoHistoryPositions:
    """Latest known ``(lat, lon)`` per entity of one type that keeps location history."""

    positions: dict[uuid.UUID, tuple[float, float]] = field(default_factory=dict)
    datatable_backed: frozenset[uuid.UUID] = frozenset()

    def get(self, entity_id: uuid.UUID) -> tuple[float, float] | None:
        return self.positions.get(entity_id)


def history_positions_for_entities(
    session: Session,
    entities: Iterable[Entity],
    *,
    binding: GeoBinding,
    track_binding: GeoTrackBinding | None,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    as_of: datetime | None = None,
) -> GeoHistoryPositions | None:
    """``None`` when the type keeps no readable location history.

    That is a type without ``geo_track_binding``, or one whose static binding
    is not latitude/longitude. An empty result means the type does keep
    history and nobody has a location yet -- a different answer.
    """

    if (
        track_binding is None
        or binding.kind != GEO_BINDING_KIND_LAT_LON
        or binding.lat_property is None
        or binding.lon_property is None
    ):
        return None
    entity_ids = [row.id for row in entities]
    if not entity_ids:
        return GeoHistoryPositions()
    axes = (track_binding.lat_property, track_binding.lon_property)
    datatable_backed_ids = datatable_backed_entity_ids(
        session,
        entity_ids=entity_ids,
        project_id=project_id,
        tenant_id=tenant_id,
        property_names=axes,
    )
    return GeoHistoryPositions(
        positions=latest_native_positions(
            session,
            entity_ids=entity_ids,
            project_id=project_id,
            tenant_id=tenant_id,
            lat_property=axes[0],
            lon_property=axes[1],
            as_of=as_of or utcnow(),
        ),
        datatable_backed=frozenset(datatable_backed_ids),
    )


__all__ = ["GeoHistoryPositions", "history_positions_for_entities"]
