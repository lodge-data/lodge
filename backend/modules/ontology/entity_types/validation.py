"""Shape validation for entity type definitions: properties, bindings, and
name format. The operational state model lives in
``operational_config_validation``.

Property shape:
  - ``name`` (str, required, snake_case-ish — letters, digits,
    underscores)
  - ``type`` (str, required) — one of ``PROPERTY_TYPES``
  - ``required`` (bool, default false)
  - ``description`` (str, optional, max 512 chars)
  - ``enum_values`` (list[str], required iff type == "enum")
  - ``temporal`` (bool, default false; never on a geometry or json property)
  - ``integer`` (bool, default false; number properties only)
"""

from __future__ import annotations

import re
from typing import Any

from backend.models.knowledge.entity_type_definitions import (
    GEO_BINDING_DRAW_ORDER,
    GEO_BINDING_DRAW_ORDER_RANGE,
    GEO_BINDING_DRAW_SHAPE,
    GEO_BINDING_KEYS,
    GEO_BINDING_KIND_LAT_LON,
    GEO_BINDING_KINDS,
    GEO_BINDING_RENDER_AS,
    GEO_BINDING_RENDER_AS_VALUES,
    GEO_BINDING_SRID,
    GEO_BINDING_TEMPORAL,
    GEO_TRACK_BINDING_KEYS,
    GEO_TRACK_BINDING_KIND_LAT_LON_SERIES,
    GEO_TRACK_BINDING_KINDS,
    PROPERTY_INTEGER,
    PROPERTY_TEMPORAL,
    PROPERTY_TYPE_GEOMETRY,
    PROPERTY_TYPE_NUMBER,
    PROPERTY_TYPES,
    STRATA,
    TEMPORAL_DECISION_ADVICE,
    TIME_BINDING_KEYS,
    TIME_BINDING_PROPERTY_TYPES,
    TIME_BINDING_VALID_FROM,
    TIME_BINDING_VALID_TO,
    UNDATED_PROPERTY_TYPES,
)
from backend.modules.ontology.entity_types import geo_shape_style_validation as style
from backend.modules.ontology.entity_types.errors import (
    DuplicateNameError as DuplicateNameError,
)
from backend.modules.ontology.entity_types.errors import (
    InvalidParentTypeError as InvalidParentTypeError,
)
from backend.modules.ontology.entity_types.errors import (
    InvalidPropertyError as InvalidPropertyError,
)
from backend.modules.ontology.entity_types.errors import (
    InvalidStratumError as InvalidStratumError,
)

# Snake-ish: letters, digits, underscores. Names like
# ``person`` / ``research_grant`` allowed; ``Research Grant``
# rejected at write time so the type can serve as a stable
# identifier in URLs + indexed columns elsewhere.
_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
PROPERTY_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")


def validate_properties(properties: list[dict[str, Any]]) -> None:
    """Validate a property list against the canonical shape.

    Raises :class:`InvalidPropertyError` with a precise reason on
    the first failure. Returns ``None`` on success — the input
    list is left untouched.
    """

    if not isinstance(properties, list):
        raise InvalidPropertyError(f"properties must be a list, got {type(properties).__name__}")
    seen_names: set[str] = set()
    for idx, prop in enumerate(properties):
        if not isinstance(prop, dict):
            raise InvalidPropertyError(
                f"property [{idx}] must be a dict, got {type(prop).__name__}"
            )
        name = prop.get("name")
        if not isinstance(name, str) or not PROPERTY_NAME_RE.match(name):
            raise InvalidPropertyError(
                f"property [{idx}] name {name!r} must match {PROPERTY_NAME_RE.pattern}"
            )
        if name in seen_names:
            raise InvalidPropertyError(
                f"property [{idx}] name {name!r} duplicates an earlier property"
            )
        seen_names.add(name)
        ptype = prop.get("type")
        if ptype not in PROPERTY_TYPES:
            raise InvalidPropertyError(
                f"property [{idx}] {name!r} type {ptype!r} must be one of "
                f"{sorted(PROPERTY_TYPES)!r}"
            )
        if "required" in prop and not isinstance(prop["required"], bool):
            raise InvalidPropertyError(f"property [{idx}] {name!r} 'required' must be bool")
        temporal = prop.get(PROPERTY_TEMPORAL, False)
        if not isinstance(temporal, bool):
            raise InvalidPropertyError(
                f"property [{idx}] {name!r} '{PROPERTY_TEMPORAL}' must be true or false"
            )
        if temporal and ptype in UNDATED_PROPERTY_TYPES:
            hint = (
                "; declare dated positions with a lat_lon geo_binding marked temporal instead"
                if ptype == PROPERTY_TYPE_GEOMETRY
                else ""
            )
            raise InvalidPropertyError(
                f"property [{idx}] {name!r} of type {ptype!r} cannot be temporal: dated "
                f"observations hold number, string, boolean or date values{hint}"
            )
        integer = prop.get(PROPERTY_INTEGER, False)
        if not isinstance(integer, bool) or (integer and ptype != PROPERTY_TYPE_NUMBER):
            raise InvalidPropertyError(
                f"property [{idx}] {name!r} '{PROPERTY_INTEGER}' must be true or false, "
                "and only a 'number' property can require whole numbers"
            )
        description = prop.get("description")
        if description is not None and (not isinstance(description, str) or len(description) > 512):
            raise InvalidPropertyError(
                f"property [{idx}] {name!r} description must be a string ≤ 512 chars"
            )
        if ptype == "enum":
            enum_values = prop.get("enum_values")
            if not isinstance(enum_values, list) or not enum_values:
                raise InvalidPropertyError(
                    f"property [{idx}] {name!r} of type 'enum' requires "
                    "non-empty 'enum_values' list"
                )
            for v in enum_values:
                if not isinstance(v, str):
                    raise InvalidPropertyError(
                        f"property [{idx}] {name!r} enum_values must all be strings"
                    )


def require_temporal_decisions(*, entity_type: str, undecided: list[str]) -> None:
    """Refuse new properties that do not say whether they change over time.

    Left unsaid, a property defaults to one flat value, and a fact that does
    change (where someone works, what their status is) then loses its history
    the first time it is updated. The writer knows what the property means;
    Lodge makes it say so.
    """

    if not undecided:
        return
    raise InvalidPropertyError(
        f"new properties {', '.join(repr(n) for n in undecided)} on entity type "
        f"{entity_type!r} must say whether they change over time. Set {TEMPORAL_DECISION_ADVICE}"
    )


def validate_geo_binding(config: dict[str, Any], *, properties: list[dict[str, Any]]) -> None:
    """Validate a type's geographic binding against its own properties.

    A binding declares HOW entities of this type get a position: which
    properties hold latitude and longitude, or which property holds a
    geometry. It is cross-checked against ``properties`` here, at the single
    write chokepoint, because a binding that names a property the type does
    not declare produces no error anywhere else -- every entity simply comes
    back ``missing`` and the map is silently empty.

    ``{}`` is valid and means unbound. Unknown keys are rejected rather than
    ignored: a typo'd ``lat_column`` must fail loudly, not silently unbind the
    type. Raises :class:`InvalidPropertyError` (already 422 at the admin API).
    """

    if not isinstance(config, dict):
        raise InvalidPropertyError("geo_binding must be an object")
    if not config:
        return
    kind = config.get("kind")
    if kind not in GEO_BINDING_KINDS:
        raise InvalidPropertyError(
            f"geo_binding.kind {kind!r} must be one of {sorted(GEO_BINDING_KINDS)!r}"
        )
    if GEO_BINDING_TEMPORAL in config:
        _validate_geo_temporal(config, kind=kind)
    unknown = sorted(set(config) - GEO_BINDING_KEYS[kind])
    if unknown:
        raise InvalidPropertyError(
            f"geo_binding for kind {kind!r} has unknown key(s) {unknown!r}; "
            f"allowed keys are {sorted(GEO_BINDING_KEYS[kind])!r}"
        )
    if "srid" in config:
        srid = config["srid"]
        # bool is an int subclass; True must not pass as an SRID.
        if isinstance(srid, bool) or not isinstance(srid, int) or srid != GEO_BINDING_SRID:
            raise InvalidPropertyError(
                f"geo_binding.srid must be {GEO_BINDING_SRID}, got {srid!r}; "
                "no other spatial reference is reprojected, so assuming one "
                "would place entities hundreds of kilometres off"
            )

    def _require(key: str, expected_type: str | tuple[str, ...]) -> str:
        return _require_declared_property(
            config,
            key=key,
            expected_type=expected_type,
            properties=properties,
            field="geo_binding",
        )

    if kind == GEO_BINDING_KIND_LAT_LON:
        lat_property = _require("lat_property", PROPERTY_TYPE_NUMBER)
        lon_property = _require("lon_property", PROPERTY_TYPE_NUMBER)
        if lat_property == lon_property:
            raise InvalidPropertyError(
                "geo_binding.lat_property and lon_property must be different properties"
            )
        _validate_render_as(config)
        return
    # wkt / geojson. The geometry property must be declared 'geometry': a WKT
    # string declared 'string' lands in value_text under an md5-hash index and
    # is structurally unqueryable.
    _require("geometry_property", PROPERTY_TYPE_GEOMETRY)
    if GEO_BINDING_DRAW_SHAPE in config and not isinstance(config[GEO_BINDING_DRAW_SHAPE], bool):
        raise InvalidPropertyError(
            f"geo_binding.{GEO_BINDING_DRAW_SHAPE} must be true or false, "
            f"got {config[GEO_BINDING_DRAW_SHAPE]!r}"
        )
    if GEO_BINDING_DRAW_ORDER in config:
        order = config[GEO_BINDING_DRAW_ORDER]
        low, high = GEO_BINDING_DRAW_ORDER_RANGE
        # bool is an int subclass; True is a typo, not a layer.
        if isinstance(order, bool) or not isinstance(order, int) or not low <= order <= high:
            raise InvalidPropertyError(
                f"geo_binding.{GEO_BINDING_DRAW_ORDER} must be a whole number "
                f"between {low} and {high}, got {order!r}"
            )
    style.validate_geo_shape_style(config, require=_require)
    _validate_render_as(config)


def _validate_geo_temporal(config: dict[str, Any], *, kind: str) -> None:
    """Dated positions are pairs of scalar coordinate observations, so only a
    ``lat_lon`` binding can keep them; a shape has no observation form."""

    temporal = config[GEO_BINDING_TEMPORAL]
    if not isinstance(temporal, bool):
        raise InvalidPropertyError(
            f"geo_binding.{GEO_BINDING_TEMPORAL} must be true or false, got {temporal!r}"
        )
    if temporal and kind != GEO_BINDING_KIND_LAT_LON:
        raise InvalidPropertyError(
            f"geo_binding.{GEO_BINDING_TEMPORAL} is only supported for kind "
            f"{GEO_BINDING_KIND_LAT_LON!r}: dated positions are stored as latitude and "
            "longitude observations, and a geometry has no observation form"
        )


def _validate_render_as(config: dict[str, Any]) -> None:
    """``render_as`` reads the same for every kind: a geometry-bound type still
    draws one mark per entity, and that mark is what the declaration governs."""

    if GEO_BINDING_RENDER_AS not in config:
        return
    render_as = config[GEO_BINDING_RENDER_AS]
    if render_as not in GEO_BINDING_RENDER_AS_VALUES:
        raise InvalidPropertyError(
            f"geo_binding.{GEO_BINDING_RENDER_AS} must be one of "
            f"{sorted(GEO_BINDING_RENDER_AS_VALUES)!r}, got {render_as!r}"
        )


def validate_time_binding(config: dict[str, Any], *, properties: list[dict[str, Any]]) -> None:
    """Validate a type's VALID-TIME binding against its own properties.

    ``geo_binding`` says where an entity is; this says when it holds. Same
    rule and same reason as the other bindings: a binding naming a property
    the type does not declare produces no error anywhere else, every entity
    simply stays timeless and the replay clock never hides it.

    ``{}`` is valid and means timeless. Either side may be given alone
    (an alert with an onset and no expiry, a company with a founding date).
    Both properties must be declared ``date`` or ``string``. ``date`` is the
    honest declaration, but nothing in the ontology coerces a date value --
    it is JSON in the property bag exactly like a string, and every connector
    that lands an ISO timestamp today lands it as ``string``. Requiring
    ``date`` would buy no guarantee and would lock the window out of the very
    data it exists for. A number is read as a Unix epoch only above
    ``parse_instant``'s floor, so a year or a yyyymmdd integer stays
    unbounded rather than landing in 1970.
    """

    if not isinstance(config, dict):
        raise InvalidPropertyError("time_binding must be an object")
    if not config:
        return
    unknown = sorted(set(config) - TIME_BINDING_KEYS)
    if unknown:
        raise InvalidPropertyError(
            f"time_binding has unknown key(s) {unknown!r}; "
            f"allowed keys are {sorted(TIME_BINDING_KEYS)!r}"
        )
    named = [key for key in (TIME_BINDING_VALID_FROM, TIME_BINDING_VALID_TO) if key in config]
    if not named:
        raise InvalidPropertyError(
            f"time_binding must name {TIME_BINDING_VALID_FROM!r}, {TIME_BINDING_VALID_TO!r} or both"
        )
    resolved = [
        _require_declared_property(
            config,
            key=key,
            expected_type=TIME_BINDING_PROPERTY_TYPES,
            properties=properties,
            field="time_binding",
        )
        for key in named
    ]
    if len(resolved) == 2 and resolved[0] == resolved[1]:
        raise InvalidPropertyError(
            f"time_binding.{TIME_BINDING_VALID_FROM} and {TIME_BINDING_VALID_TO} must be "
            "different properties"
        )
    temporal_names = {
        prop.get("name")
        for prop in properties
        if isinstance(prop, dict) and prop.get(PROPERTY_TEMPORAL) is True
    }
    for name in resolved:
        if name in temporal_names:
            raise InvalidPropertyError(
                f"time_binding names {name!r}, which is temporal; the entity's own "
                "validity window must be a flat property, not a dated series"
            )


def validate_geo_track_binding(config: dict[str, Any], *, properties: list[dict[str, Any]]) -> None:
    """Validate a type's MOTION binding against its own properties.

    ``geo_binding`` says where an entity of this type is; this says how it
    moved. The two are validated the same way and for the same reason -- a
    binding naming a property the type does not declare produces no error
    anywhere else, it just returns an empty track forever and looks like a
    fleet that stopped reporting.

    ``{}`` is valid and means "does not move". Unknown keys are rejected rather
    than ignored, ``srid`` must be 4326 because nothing reprojects, and the two
    properties must be distinct: a binding pointing both axes at one column
    draws every asset on the 45-degree diagonal, which is a plausible-looking
    map and a completely wrong one.

    ``lat_property`` / ``lon_property`` are checked as declared ``number``
    properties, which is what a lat/lon column materializes as. The optional
    ``path_property`` must be declared ``geometry``: its cells hold the road
    polyline the SOURCE supplied for that leg, and a LINESTRING declared
    ``string`` lands in ``value_text`` under an md5-hash index and is
    structurally unqueryable -- the same trap ``geo_binding.geometry_property``
    guards against.

    Whether the named properties have observations is not knowable from the
    type definition alone: observations may be DataTable-backed refs or native
    governed rows, both per entity. The reader therefore reports an entity with
    neither source as having no geographic history rather than failing here.
    """

    if not isinstance(config, dict):
        raise InvalidPropertyError("geo_track_binding must be an object")
    if not config:
        return
    kind = config.get("kind")
    if kind not in GEO_TRACK_BINDING_KINDS:
        raise InvalidPropertyError(
            f"geo_track_binding.kind {kind!r} must be one of {sorted(GEO_TRACK_BINDING_KINDS)!r}"
        )
    unknown = sorted(set(config) - GEO_TRACK_BINDING_KEYS[kind])
    if unknown:
        raise InvalidPropertyError(
            f"geo_track_binding for kind {kind!r} has unknown key(s) {unknown!r}; "
            f"allowed keys are {sorted(GEO_TRACK_BINDING_KEYS[kind])!r}"
        )
    if "srid" in config:
        srid = config["srid"]
        # bool is an int subclass; True must not pass as an SRID.
        if isinstance(srid, bool) or not isinstance(srid, int) or srid != GEO_BINDING_SRID:
            raise InvalidPropertyError(
                f"geo_track_binding.srid must be {GEO_BINDING_SRID}, got {srid!r}; "
                "no other spatial reference is reprojected, so assuming one "
                "would draw the route hundreds of kilometres off"
            )

    if kind == GEO_TRACK_BINDING_KIND_LAT_LON_SERIES:
        lat_property = _require_declared_property(
            config,
            key="lat_property",
            expected_type=PROPERTY_TYPE_NUMBER,
            properties=properties,
            field="geo_track_binding",
        )
        lon_property = _require_declared_property(
            config,
            key="lon_property",
            expected_type=PROPERTY_TYPE_NUMBER,
            properties=properties,
            field="geo_track_binding",
        )
        if lat_property == lon_property:
            raise InvalidPropertyError(
                "geo_track_binding.lat_property and lon_property must be different properties"
            )
        if "path_property" in config:
            # No separate "must differ from lat/lon" check: this key demands
            # 'geometry' and those two demand 'number', so naming one property
            # twice is already refused by the type mismatch, with a message that
            # says more about what went wrong.
            _require_declared_property(
                config,
                key="path_property",
                expected_type=PROPERTY_TYPE_GEOMETRY,
                properties=properties,
                field="geo_track_binding",
            )


def validate_avatar_property(name: str, *, properties: list[dict[str, Any]]) -> None:
    """The avatar binding must name one of the type's own url or string
    properties. A name that resolves to nothing fails nowhere else: every
    entity just keeps its kind mark."""

    _require_declared_property(
        {"avatar_property": name},
        key="avatar_property",
        expected_type=("url", "string"),
        properties=properties,
        field="avatar",
    )


def _require_declared_property(
    config: dict[str, Any],
    *,
    key: str,
    expected_type: str | tuple[str, ...],
    properties: list[dict[str, Any]],
    field: str,
) -> str:
    """Resolve one binding key to a declared property of the right type.

    Shared by both bindings so the two cannot drift: the failure this catches
    (a binding naming a property that does not exist, or one declared as the
    wrong type) is silent in exactly the same way for both, and a second local
    copy of the check is how the two would come to disagree about which types
    are acceptable.
    """

    declared_types = {
        prop.get("name"): prop.get("type")
        for prop in properties
        if isinstance(prop, dict) and isinstance(prop.get("name"), str)
    }
    value = config.get(key)
    if not isinstance(value, str) or not value:
        raise InvalidPropertyError(f"{field}.{key} must be a non-empty string")
    if value not in declared_types:
        raise InvalidPropertyError(
            f"{field}.{key} {value!r} is not a declared property of this type"
        )
    actual = declared_types[value]
    accepted = (expected_type,) if isinstance(expected_type, str) else expected_type
    if actual not in accepted:
        wanted = accepted[0] if len(accepted) == 1 else f"one of {sorted(accepted)!r}"
        raise InvalidPropertyError(
            f"{field}.{key} {value!r} is declared type {actual!r}; "
            f"a {config.get('kind', field)!r} binding requires type {wanted!r}"
            if len(accepted) == 1
            else f"{field}.{key} {value!r} is declared type {actual!r}; "
            f"a {config.get('kind', field)!r} binding requires {wanted}"
        )
    return value


def _validate_name(name: str) -> None:
    if not _NAME_RE.match(name):
        raise InvalidPropertyError(
            f"name {name!r} must match {_NAME_RE.pattern} "
            "(lowercase letters, digits, underscores; first char a letter)"
        )


def _validate_stratum(stratum: str) -> None:
    if stratum not in STRATA:
        raise InvalidStratumError(f"stratum {stratum!r} must be one of {sorted(STRATA)!r}")
