"""Type property, geographic and temporal declarations for workspace control."""

TYPE_PROPERTY_SCHEMA = {
    "properties": {
        "type": "array",
        "description": (
            "Property definitions {name, type, required?, description?, "
            "enum_values?, temporal, integer?}. Every new property states "
            "temporal: ask whether its value can differ for the same record on "
            "two different dates. If it can, temporal: true, and writes then take "
            "dated values and never overwrite its history; if it cannot, "
            "temporal: false. Entity writes refuse properties the type does not "
            "declare, and are checked against each declared type; integer: true "
            "on a number requires whole numbers."
        ),
    },
    "operational_config": {"type": "object"},
    "type_aliases": {"type": "array"},
    "geo_binding": {
        "type": "object",
        "description": (
            "How entities of this type get a position on the map. This "
            "declaration is the ONLY thing that places entities "
            "geographically: a property merely named 'location', "
            "'latitude', or 'geometry' places nothing on its own. Use "
            "{'kind': 'lat_lon', 'lat_property': <name>, 'lon_property': "
            "<name>} when coordinates live in two number properties, or "
            "{'kind': 'wkt'|'geojson', 'geometry_property': <name>} when "
            "one geometry property holds the shape. Every named property "
            "must already be declared on this type with the matching "
            "property type ('number' for lat/lon, 'geometry' for a "
            "geometry). Declaring a binding places the type's existing "
            "entities immediately, so no separate backfill or mapping "
            "contract is needed to fill it. Pass {} to unbind. srid, if "
            "given, must be 4326. Add 'temporal': true to a lat_lon binding "
            "when positions change over time: coordinates are then written "
            "as dated values and kept as a location history. A wkt/geojson "
            "binding may raise its polygons as 3D massing on the terrain "
            "with 'height_property': <number property, the top above "
            "ground>, 'height_unit': 'm'|'ft' (required with it), and "
            "optionally 'base_height_property': <number property, the "
            "bottom above ground, same unit>; and colour them with "
            "'color_property': <name> plus 'color_scale': 'categorical' "
            "(string, enum, boolean or number property) or 'numeric' "
            "(number property). Raised shapes are clickable like marks. "
            "Records with no positive height draw as flat fills. Styling "
            "re-places nothing."
        ),
    },
    "geo_track_binding": {
        "type": "object",
        "description": (
            "How logical time-series fields place an entity at the map "
            "playhead. Use {'kind':'lat_lon_series','lat_property':<name>,"
            "'lon_property':<name>} for location-over-time. The named "
            "number properties may be backed by a DataTable OR by native "
            "attributed entity observations; the binding names fields, "
            "not storage. Use geo_binding.temporal for dated property "
            "writes. Pass {} to clear the temporal binding. Never "
            "call place_entity_type_geometry for a geo_track_binding: "
            "tracks resolve at read time from valid-time observations."
        ),
    },
    "time_binding": {
        "type": "object",
        "description": (
            "WHEN entities of this type are valid: "
            "{'valid_from_property':<name>,'valid_to_property':<name>}, "
            "either key alone is fine. Both must be declared 'date' or "
            "'string' properties of this type holding ISO 8601 values "
            "(a connector usually lands a timestamp as 'string'). "
            "The window lands on every entity "
            "at property sync and the map replay clock hides an entity "
            "(its mark and its zone) outside it, so an alert with an "
            "expiry disappears when it expires. Pass {} to make the type "
            "timeless again."
        ),
    },
}
