"""The drawable shapes of ``POST /network/geo/structures``, one payload each.

Serialises a geometry-bound entity into what the map's zone layers read: the
GeoJSON shape, its discriminator, its stacking and valid window, and -- when
the type's ``geo_binding`` declares a shape style -- the height it is raised
to and the value it is coloured by.

Style values are read from the caller's own view of each entity: the public
property bag plus only the protected values the current principal may read.
A shape is never raised or coloured by a value its viewer could not open on
the entity's card, because the height of a building IS that value.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any

from sqlmodel import Session, col, select

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.geo_shape_style import GEO_BINDING_COLOR_SCALE_NUMERIC
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.geo.bindings import GeoBinding, GeoShapeStyle
from backend.modules.ontology.geo.placement import strict_float
from backend.modules.permissions.data_access.property_values import readable_values

_GEOMETRY_KINDS = {
    "Polygon": "polygon",
    "MultiPolygon": "polygon",
    "LineString": "line",
    "MultiLineString": "line",
}


def structure_payload(
    entity_id: Any,
    entity_type: str,
    facts: Mapping[str, Any],
    wkt_value: str,
    binding: GeoBinding | None,
) -> dict | None:
    """One drawable shape, or None when the geometry will not parse.

    ``geometry_kind`` is a DISCRIMINATOR rather than a hint, and it is why this
    route does not simply hand back the GeoJSON type. Routes and corridors land
    in the same client layer, and a fill paint applied to a LineString draws
    nothing and reports no error -- so the client switches on a field this
    route owns rather than on a shape it has to classify itself.
    """

    from shapely import from_wkt
    from shapely.geometry import mapping

    try:
        geometry = from_wkt(wkt_value)
    except Exception:
        # A placement whose WKT no longer parses is a repair job, not a reason
        # to fail the viewport: the other fences in the box are still drawable.
        return None
    if geometry.is_empty:
        return None
    kind = _GEOMETRY_KINDS.get(geometry.geom_type)
    if kind is None:
        # A point-bound entity is already drawn as a mark. Anything else is a
        # shape this route has no contract for, and emitting it would make the
        # discriminator a lie.
        return None
    bounds = geometry.bounds
    style = binding.style if binding is not None else None
    values: Mapping[str, Any] = facts.get("style_values") or {}
    return {
        "entity_id": str(entity_id),
        "entity_type": entity_type,
        "label": facts.get("label", ""),
        "geometry_kind": kind,
        "geometry": mapping(geometry),
        "bounds": [bounds[0], bounds[1], bounds[2], bounds[3]],
        # WHERE IN THE STACK the ontology wants this painted, from the type's
        # geo_binding. Stacking is a statement about what the map MEANS, so the
        # client is told rather than left to infer it.
        "draw_order": binding.draw_order if binding is not None else 0,
        # WHAT THE ZONE MEANS: one of ``GEOFENCE_ZONE_KINDS`` for a fence, and
        # None for any other geometry-bound object, which has no such intent.
        "zone_kind": facts.get("zone_kind"),
        # WHEN THE ZONE HOLDS: epoch seconds, None = unbounded.
        "valid_from": facts.get("valid_from"),
        "valid_to": facts.get("valid_to"),
        # HOW HIGH, in metres above the ground, or None to draw flat. Only a
        # polygon has a footprint to raise.
        "extrusion": shape_extrusion(style, values) if kind == "polygon" else None,
        "color": shape_color(style, values),
    }


def shape_extrusion(
    style: GeoShapeStyle | None, values: Mapping[str, Any]
) -> dict[str, float] | None:
    """``{"height_m", "base_m"}`` for a raised shape, or None to draw it flat.

    Height is the TOP above the ground and base the BOTTOM, both converted
    from the declared unit. A missing, non-numeric, or non-positive height
    draws flat, as does a top at or below its base: a shape is only raised by
    a height that exists. An absent base is grade; a base that is present but
    unreadable or negative draws flat rather than guessing grade for it.
    """

    if style is None or style.height_property is None:
        return None
    top = strict_float(values.get(style.height_property))
    if top is None or top <= 0:
        return None
    bottom = 0.0
    if style.base_height_property is not None:
        raw_base = values.get(style.base_height_property)
        if raw_base is not None:
            base = strict_float(raw_base)
            if base is None or base < 0:
                return None
            bottom = base
    if top <= bottom:
        return None
    scale = style.metres_per_unit
    return {"height_m": top * scale, "base_m": bottom * scale}


def shape_color(style: GeoShapeStyle | None, values: Mapping[str, Any]) -> dict[str, Any] | None:
    """The colour-by reading for one shape, or None when the type declares none.

    ``value`` is None when the entity has no readable value, which the client
    draws in the no-value colour rather than omitting: a building with no
    status is still a building.
    """

    if style is None or style.color_property is None:
        return None
    raw = values.get(style.color_property)
    value: str | float | None
    if style.color_scale == GEO_BINDING_COLOR_SCALE_NUMERIC:
        value = strict_float(raw)
    else:
        value = _category(raw)
    return {"property": style.color_property, "scale": style.color_scale, "value": value}


def structure_facts(
    session: Session,
    shapes: Sequence[tuple[Any, str]],
    bindings: Mapping[str, GeoBinding],
) -> dict[Any, dict[str, Any]]:
    """Name, zone kind, window and style values for ``(entity_id, entity_type)`` shapes.

    Protected values are joined in a second, policy-filtered query only for
    the shapes whose type declares a style, and only for the properties that
    style reads.
    """

    if not shapes:
        return {}
    wanted_by_id: dict[Any, tuple[str, ...]] = {}
    for entity_id, entity_type in shapes:
        binding = bindings.get(entity_type)
        if binding is not None and binding.style is not None:
            wanted_by_id[entity_id] = binding.style.property_names
    facts: dict[Any, dict[str, Any]] = {}
    for row in session.exec(
        select(  # type: ignore[call-overload]
            Entity.id,
            Entity.canonical_name,
            Entity.properties,
            Entity.valid_from,
            Entity.valid_to,
        ).where(col(Entity.id).in_([entity_id for entity_id, _ in shapes]))
    ).all():
        properties = row[2] or {}
        wanted = wanted_by_id.get(row[0], ())
        facts[row[0]] = {
            "label": str(row[1] or ""),
            "zone_kind": properties.get("zone_kind"),
            # Epoch seconds, None = unbounded: the same clock the packed graph
            # speaks, so the zone layer and the marks hide on one predicate.
            "valid_from": row[3].timestamp() if row[3] is not None else None,
            "valid_to": row[4].timestamp() if row[4] is not None else None,
            "style_values": {name: properties[name] for name in wanted if name in properties},
        }
    styled = [entity_id for entity_id in wanted_by_id if entity_id in facts]
    if styled:
        names = sorted({name for entity_id in styled for name in wanted_by_id[entity_id]})
        protected = readable_values(session, AssetKind.ENTITY, styled, names=names)
        for entity_id in styled:
            private = protected.get(entity_id, {})
            for name in wanted_by_id[entity_id]:
                if name in private:
                    facts[entity_id]["style_values"][name] = private[name]
    return facts


def _category(value: Any) -> str | None:
    """The category a stored value falls in, as a stable string, or None."""

    if value is None:
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        number = float(value)
        if not math.isfinite(number):
            return None
        return str(int(number)) if number.is_integer() else repr(number)
    if isinstance(value, str):
        stripped = value.strip()
        return stripped or None
    return None


__all__ = ["shape_color", "shape_extrusion", "structure_facts", "structure_payload"]
