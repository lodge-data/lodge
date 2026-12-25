"""How a geometry-bound type's shapes are styled on the map.

Part of ``entity_type_definitions.geo_binding`` (geometry kinds only, every key
optional), kept in its own module so the binding's key sets can include it
without the type model growing a second concern.
"""

from __future__ import annotations

# How a geometry-bound shape is STYLED on the map (geometry kinds only, all
# optional). Declared on the type for the same reason as ``draw_order``: what
# a footprint's height or colour means is a statement about the ontology, not
# the frontend build.
#
# ``height_property`` names a number property holding the TOP of the shape
# above the ground, and ``height_unit`` (required with it) says whether that
# number is metres or feet. ``base_height_property`` optionally names a number
# property holding the BOTTOM above the ground, in the same unit, for a shape
# that does not start at grade (a canopy, an elevated deck). A shape whose
# height is missing, not positive, or not above its base draws flat.
#
# ``color_property`` names the property the shape is coloured by and
# ``color_scale`` (required with it) says how: ``categorical`` gives each
# distinct value its own palette colour, ``numeric`` places a number property
# on the sequential ramp. Both are the network view's own chart palettes.
GEO_BINDING_HEIGHT_PROPERTY = "height_property"
GEO_BINDING_BASE_HEIGHT_PROPERTY = "base_height_property"
GEO_BINDING_HEIGHT_UNIT = "height_unit"
#: Metres per declared unit. The map works in metres; feet convert once, on
#: the server, so no client can disagree about a building's height.
GEO_BINDING_HEIGHT_UNITS: dict[str, float] = {"m": 1.0, "ft": 0.3048}
GEO_BINDING_COLOR_PROPERTY = "color_property"
GEO_BINDING_COLOR_SCALE = "color_scale"
GEO_BINDING_COLOR_SCALE_CATEGORICAL = "categorical"
GEO_BINDING_COLOR_SCALE_NUMERIC = "numeric"
GEO_BINDING_COLOR_SCALES: tuple[str, ...] = (
    GEO_BINDING_COLOR_SCALE_CATEGORICAL,
    GEO_BINDING_COLOR_SCALE_NUMERIC,
)
GEO_SHAPE_STYLE_KEYS: frozenset[str] = frozenset(
    {
        GEO_BINDING_HEIGHT_PROPERTY,
        GEO_BINDING_BASE_HEIGHT_PROPERTY,
        GEO_BINDING_HEIGHT_UNIT,
        GEO_BINDING_COLOR_PROPERTY,
        GEO_BINDING_COLOR_SCALE,
    }
)
