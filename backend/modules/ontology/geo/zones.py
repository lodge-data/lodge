"""Which entity types the map paints as zones.

A zone is a shape drawn on the ground: a geofence, a routed corridor, a
weather warning polygon, a county. The map draws them through one route
(``POST /network/geo/structures``) and this is the one place that decides
which types that route answers for when the caller does not say.
"""

from __future__ import annotations

from collections.abc import Mapping

from backend.models.knowledge.entity_type_definitions import (
    GEO_BINDING_KIND_GEOJSON,
    GEO_BINDING_KIND_WKT,
)
from backend.modules.ontology.geo.bindings import GeoBinding

#: Types the map has always drawn as zones. A geofence carries its intent
#: (``zone_kind``); a route is a corridor line. Neither needs a geometry
#: binding to qualify, since both are placed by their own writers.
ALWAYS_ZONE_TYPES: tuple[str, ...] = ("geofence", "route")

_SHAPE_KINDS = frozenset({GEO_BINDING_KIND_WKT, GEO_BINDING_KIND_GEOJSON})


def drawable_zone_types(bindings: Mapping[str, GeoBinding]) -> list[str]:
    """The types whose shapes the map paints, in a stable order.

    Every type bound to a geometry qualifies unless its binding opted out
    with ``draw_shape: false``; a lat/lon type is a mark, never a zone. The
    result can be empty, and a caller must treat empty as "draw nothing"
    rather than "no filter": the structures query reads an absent type
    filter as every geometry-bound object in the box.
    """

    names = list(ALWAYS_ZONE_TYPES)
    for name in sorted(bindings):
        binding = bindings[name]
        if name in names:
            continue
        if binding.kind in _SHAPE_KINDS and binding.draw_shape:
            names.append(name)
    return names
