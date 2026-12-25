"""OpenAPI field descriptions shared by the entity type create and update bodies.

One copy per behaviour: the two bodies describe the same fields, and a copy per
body drifts the first time the workflow changes.
"""

from __future__ import annotations

from backend.models.knowledge.entity_type_definitions import (
    GEO_BINDING_KINDS,
    PROPERTY_TYPES,
    UNDATED_PROPERTY_TYPES,
)

PROPERTIES_DESCRIPTION = (
    "List of property dicts. Each must carry 'name', "
    f"'type' in {sorted(PROPERTY_TYPES)!r}, and (optional) 'required', 'description', "
    "'enum_values' (required iff type == 'enum') and 'temporal'. 'temporal': true marks "
    "a time-varying property (a location, an occupation, a status): entity writes then "
    "refuse a flat value for it and take dated values {value, valid_from, valid_to?}, "
    "stored as time-series observations. A property of type "
    f"{' or '.join(repr(t) for t in sorted(UNDATED_PROPERTY_TYPES))} cannot be temporal. "
    "A 'json' property holds a structured value (an object such as a route plan, an "
    "array, or a scalar) stored as given; declare structured values 'json', since a "
    "'string' property refuses an object. "
    "Every property you add must state 'temporal' true or false explicitly, or the "
    "write is refused: ask whether the value can differ for the same record on two "
    "different dates. Entity writes refuse a property the type does not declare. "
    "'integer': true on a 'number' property requires whole numbers. Entity writes "
    "check every declared property's value against its type: unambiguous values are "
    "normalized (a numeric string to a number, 'true'/'false' to a boolean, a date to "
    "ISO 8601, a geometry to WKT) and anything else is refused with 422."
)

# Geography is DECLARED, never sniffed from property names. This description
# is the wire-level statement of that: the binding names which of the type's
# own properties carry position, and the service layer cross-checks the names
# and their declared types before anything is written.
GEO_BINDING_DESCRIPTION = (
    "Declares how entities of this type get a position on the map. "
    f"``{{}}`` means unbound. Otherwise ``kind`` is one of {sorted(GEO_BINDING_KINDS)!r}: "
    "``lat_lon`` names ``lat_property`` and ``lon_property``; ``wkt`` and "
    "``geojson`` name a ``geometry_property`` that must be declared with type "
    "'geometry'. An optional ``srid`` must be 4326, because nothing is "
    "reprojected and assuming another reference would place entities hundreds "
    "of kilometres off. A ``lat_lon`` binding may set ``temporal: true``: positions "
    "are then dated latitude/longitude observations (entity writes refuse flat "
    "coordinates and take dated values), and the type keeps a location history as a "
    "``geo_track_binding`` over the same two properties would. A ``wkt`` or "
    "``geojson`` binding may also style its shapes: ``height_property`` (a number "
    "property holding the shape's top above the ground) with ``height_unit`` 'm' or "
    "'ft', and optionally ``base_height_property`` (a number property holding its "
    "bottom, same unit), raises polygons as 3D massing on the terrain; "
    "``color_property`` with ``color_scale`` 'categorical' (string, enum, boolean or "
    "number property) or 'numeric' (number property) colours them by that value. A "
    "shape with no positive height above its base draws flat. Changing ``kind`` or a "
    "placement property re-places this type's entities in the same transaction; "
    "changing only the style re-places nothing."
)

# Separate from the geo binding on purpose: one says where an entity IS, the
# other says how it MOVED, and a type can declare either, both, or neither.
GEO_TRACK_BINDING_DESCRIPTION = (
    "Declares how entities of this type move. ``{}`` means the type does not "
    "move. Otherwise ``kind`` is 'lat_lon_series' naming ``lat_property`` and "
    "``lon_property``, which must be time-series properties whose backing "
    "DataTable holds the observations. The OPTIONAL ``path_property`` names a "
    "property declared with type 'geometry' whose cells hold the road polyline "
    "the SOURCE supplied for that leg; when present the map draws that real "
    "geometry and labels it 'supplied', and when absent it connects the "
    "observations and labels the result 'observed'. Nothing is ever "
    "interpolated into road shape by Lodge. An optional ``srid`` must be 4326. "
    "Changing this binding re-places nothing: motion is read from the source "
    "table at query time."
)
TIME_BINDING_DESCRIPTION = (
    "When entities of this type are valid. {} means timeless. Otherwise "
    "{'valid_from_property': str, 'valid_to_property': str}, either key "
    "optional, each naming one of the type's own 'date' or 'string' properties "
    "holding ISO 8601 values. The window "
    "is derived onto every entity at property sync and drives the map replay "
    "clock and as-of reads."
)


# Shared by create and update for the same reason ``GEO_BINDING_DESCRIPTION``
# is: the two bodies describe one behaviour, and a copy per body drifts the
# first time the workflow changes.
DEFER_GEO_PLACEMENT_DESCRIPTION = (
    "Save the binding without placing this type's entities in the same "
    "request. Needed only for a type with more entities than can be placed "
    "inline, which is otherwise refused with 413. Setting it commits to "
    "finishing the pass via POST /admin/entity-types/{type_id}/place-geometry, "
    "which places in resumable slices; until that completes the type is bound "
    "with entities not yet on the map, which the placement report shows as "
    "entities above zero with nothing placed."
)
