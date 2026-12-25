"""Validation of a geometry binding's shape style: height and colour-by.

Cross-checked against the type's own properties at the single type-write
chokepoint, for the reason every binding is: a style naming a property the
type does not declare produces no error anywhere else. The shape would simply
draw flat and grey, and nobody would learn why.
"""

from __future__ import annotations

from typing import Any, Callable

from backend.models.knowledge.entity_type_definitions import (
    GEO_BINDING_DRAW_SHAPE,
    PROPERTY_TYPE_BOOLEAN,
    PROPERTY_TYPE_ENUM,
    PROPERTY_TYPE_NUMBER,
    PROPERTY_TYPE_STRING,
)
from backend.models.knowledge.geo_shape_style import (
    GEO_BINDING_BASE_HEIGHT_PROPERTY,
    GEO_BINDING_COLOR_PROPERTY,
    GEO_BINDING_COLOR_SCALE,
    GEO_BINDING_COLOR_SCALE_NUMERIC,
    GEO_BINDING_COLOR_SCALES,
    GEO_BINDING_HEIGHT_PROPERTY,
    GEO_BINDING_HEIGHT_UNIT,
    GEO_BINDING_HEIGHT_UNITS,
    GEO_SHAPE_STYLE_KEYS,
)
from backend.modules.ontology.entity_types.errors import InvalidPropertyError

#: What a categorical colour can be read from: a value with a finite set of
#: distinct readings. A number is allowed too, for status codes.
_CATEGORICAL_TYPES: tuple[str, ...] = (
    PROPERTY_TYPE_STRING,
    PROPERTY_TYPE_ENUM,
    PROPERTY_TYPE_BOOLEAN,
    PROPERTY_TYPE_NUMBER,
)

#: Resolves one binding key to a declared property of an accepted type, raising
#: otherwise. Supplied by ``validate_geo_binding`` so both share one check.
RequireProperty = Callable[[str, "str | tuple[str, ...]"], str]


def validate_geo_shape_style(config: dict[str, Any], *, require: RequireProperty) -> None:
    """Refuse a height or colour declaration the map could not honour."""

    if not GEO_SHAPE_STYLE_KEYS & set(config):
        return
    if config.get(GEO_BINDING_DRAW_SHAPE) is False:
        raise InvalidPropertyError(
            f"geo_binding.{GEO_BINDING_DRAW_SHAPE} is false, so the shape is not drawn and "
            "cannot be raised or coloured; remove the style keys or draw the shape"
        )
    _validate_height(config, require=require)
    _validate_color(config, require=require)


def _validate_height(config: dict[str, Any], *, require: RequireProperty) -> None:
    has_height = GEO_BINDING_HEIGHT_PROPERTY in config
    if not has_height:
        for dependent in (GEO_BINDING_BASE_HEIGHT_PROPERTY, GEO_BINDING_HEIGHT_UNIT):
            if dependent in config:
                raise InvalidPropertyError(
                    f"geo_binding.{dependent} requires geo_binding.{GEO_BINDING_HEIGHT_PROPERTY}"
                )
        return
    height = require(GEO_BINDING_HEIGHT_PROPERTY, PROPERTY_TYPE_NUMBER)
    unit = config.get(GEO_BINDING_HEIGHT_UNIT)
    if unit not in GEO_BINDING_HEIGHT_UNITS:
        raise InvalidPropertyError(
            f"geo_binding.{GEO_BINDING_HEIGHT_UNIT} must be one of "
            f"{sorted(GEO_BINDING_HEIGHT_UNITS)!r}, got {unit!r}; a height without a "
            "declared unit is off by a factor of 3.28 half the time"
        )
    if GEO_BINDING_BASE_HEIGHT_PROPERTY in config:
        base = require(GEO_BINDING_BASE_HEIGHT_PROPERTY, PROPERTY_TYPE_NUMBER)
        if base == height:
            raise InvalidPropertyError(
                f"geo_binding.{GEO_BINDING_BASE_HEIGHT_PROPERTY} and "
                f"{GEO_BINDING_HEIGHT_PROPERTY} must be different properties"
            )


def _validate_color(config: dict[str, Any], *, require: RequireProperty) -> None:
    has_color = GEO_BINDING_COLOR_PROPERTY in config
    if not has_color:
        if GEO_BINDING_COLOR_SCALE in config:
            raise InvalidPropertyError(
                f"geo_binding.{GEO_BINDING_COLOR_SCALE} requires "
                f"geo_binding.{GEO_BINDING_COLOR_PROPERTY}"
            )
        return
    scale = config.get(GEO_BINDING_COLOR_SCALE)
    if scale not in GEO_BINDING_COLOR_SCALES:
        raise InvalidPropertyError(
            f"geo_binding.{GEO_BINDING_COLOR_SCALE} must be one of "
            f"{sorted(GEO_BINDING_COLOR_SCALES)!r}, got {scale!r}"
        )
    accepted = (
        PROPERTY_TYPE_NUMBER if scale == GEO_BINDING_COLOR_SCALE_NUMERIC else _CATEGORICAL_TYPES
    )
    require(GEO_BINDING_COLOR_PROPERTY, accepted)
