"""Resolving a project's declared geo bindings, branch-correctly and once.

``entity_type_definitions.geo_binding`` is the declaration; this module turns
it into the small immutable shape the placement writer consumes, and answers
"which types in this project are bound" without every caller re-deriving the
branch overlay.

The per-session cache exists because ``sync_entity_property_values`` runs on
EVERY entity write in the product. Without it, adding placement would add one
type-registry query per entity written during extraction. The cache is exact
rather than best-effort, and what makes it exact is that every writer of
``geo_binding`` goes through :func:`apply_geo_binding_change`, which owns both
halves of the transition: dropping the cache and moving the type's entities on
or off the map. There are three writers today (``entity_types.crud``, branch
merge promotion, and the property-rename migration) and a fourth needs no new
invalidation code, only that call.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import (
    branch_scope_clause,
    current_project_branch_id,
)
from backend.models.knowledge.entity_type_definitions import (
    GEO_BINDING_DRAW_ORDER,
    GEO_BINDING_DRAW_SHAPE,
    GEO_BINDING_KIND_LAT_LON,
    GEO_BINDING_KINDS,
    GEO_BINDING_TEMPORAL,
    GEO_TRACK_BINDING_KIND_LAT_LON_SERIES,
    EntityTypeDefinition,
)
from backend.models.knowledge.geo_shape_style import (
    GEO_BINDING_BASE_HEIGHT_PROPERTY,
    GEO_BINDING_COLOR_PROPERTY,
    GEO_BINDING_COLOR_SCALE,
    GEO_BINDING_COLOR_SCALES,
    GEO_BINDING_HEIGHT_PROPERTY,
    GEO_BINDING_HEIGHT_UNIT,
    GEO_BINDING_HEIGHT_UNITS,
)

if TYPE_CHECKING:
    from backend.modules.ontology.geo.track_bindings import GeoTrackBinding


@dataclass(frozen=True)
class GeoShapeStyle:
    """How a geometry-bound type's shapes are raised and coloured on the map.

    Every field is optional. ``height_property`` and ``base_height_property``
    are read in ``metres_per_unit`` units; ``color_scale`` is set exactly when
    ``color_property`` is.
    """

    height_property: str | None = None
    base_height_property: str | None = None
    metres_per_unit: float = 1.0
    color_property: str | None = None
    color_scale: str | None = None

    @property
    def property_names(self) -> tuple[str, ...]:
        """The properties a shape's style is read from."""

        names = (self.height_property, self.base_height_property, self.color_property)
        return tuple(name for name in names if name)


@dataclass(frozen=True)
class GeoBinding:
    """One entity type's declared route from properties to a position, and how
    its shapes are drawn.

    ``placement_key`` is the definition of a MATERIAL binding change: two
    bindings with the same key resolve every entity identically, so a re-save
    that only changes presentation (stacking, zone paint, height, colour) does
    not re-place the type's entities. ``srid`` is deliberately absent -- validation
    pins it to 4326, so it can never change placement.
    """

    kind: str
    lat_property: str | None = None
    lon_property: str | None = None
    geometry_property: str | None = None
    #: Geometry kinds only: whether the map paints the shape as a zone.
    draw_shape: bool = True
    #: Geometry kinds only: where in the stack the shape is painted. Higher
    #: draws later, so higher is nearer the viewer.
    draw_order: int = 0
    #: lat_lon only: positions are dated observations of the two coordinate
    #: properties. Part of ``placement_key`` because turning it on changes where
    #: an entity is placed from (its latest dated position).
    temporal: bool = False
    #: Geometry kinds only: height and colour-by.
    style: GeoShapeStyle | None = None

    @property
    def placement_key(self) -> tuple[str, str | None, str | None, str | None, bool]:
        """What decides where each entity lands; nothing else re-places a type."""

        return (
            self.kind,
            self.lat_property,
            self.lon_property,
            self.geometry_property,
            self.temporal,
        )

    @property
    def source_property_names(self) -> dict[str, str]:
        """The properties this binding reads, recorded on every placed row."""

        if self.kind == GEO_BINDING_KIND_LAT_LON:
            return {"lat": self.lat_property or "", "lon": self.lon_property or ""}
        return {"geometry": self.geometry_property or ""}


def geo_binding_from_config(config: Mapping[str, Any] | None) -> GeoBinding | None:
    """Parse a stored ``geo_binding`` value, or ``None`` when the type is unbound.

    Tolerant of a malformed stored value (returns ``None``) rather than raising:
    ``validate_geo_binding`` is the gate on the way in, and a type row that
    somehow holds a shape this cannot read must leave its entities unplaced,
    not break every entity write in the project.
    """

    if not isinstance(config, Mapping) or not config:
        return None
    kind = config.get("kind")
    if kind not in GEO_BINDING_KINDS:
        return None
    if kind == GEO_BINDING_KIND_LAT_LON:
        lat_property = config.get("lat_property")
        lon_property = config.get("lon_property")
        if not isinstance(lat_property, str) or not isinstance(lon_property, str):
            return None
        if not lat_property or not lon_property:
            return None
        return GeoBinding(
            kind=kind,
            lat_property=lat_property,
            lon_property=lon_property,
            temporal=config.get(GEO_BINDING_TEMPORAL) is True,
        )
    geometry_property = config.get("geometry_property")
    if not isinstance(geometry_property, str) or not geometry_property:
        return None
    draw_shape = config.get(GEO_BINDING_DRAW_SHAPE, True)
    raw_order = config.get(GEO_BINDING_DRAW_ORDER, 0)
    # bool is an int subclass, and True as a draw order is a typo rather than
    # a stacking decision.
    draw_order = raw_order if isinstance(raw_order, int) and not isinstance(raw_order, bool) else 0
    return GeoBinding(
        kind=kind,
        geometry_property=geometry_property,
        draw_shape=draw_shape if isinstance(draw_shape, bool) else True,
        draw_order=draw_order,
        style=_shape_style_from_config(config),
    )


def _shape_style_from_config(config: Mapping[str, Any]) -> GeoShapeStyle | None:
    """The stored shape style, or ``None`` when the type declares none.

    Tolerant like the parse around it: a half-valid stored style keeps the part
    it can read rather than breaking the structures read for the project.
    """

    def name(key: str) -> str | None:
        value = config.get(key)
        return value if isinstance(value, str) and value else None

    metres_per_unit = GEO_BINDING_HEIGHT_UNITS.get(str(config.get(GEO_BINDING_HEIGHT_UNIT)))
    height = name(GEO_BINDING_HEIGHT_PROPERTY) if metres_per_unit is not None else None
    color = name(GEO_BINDING_COLOR_PROPERTY)
    scale = config.get(GEO_BINDING_COLOR_SCALE)
    if scale not in GEO_BINDING_COLOR_SCALES:
        color = None
    if height is None and color is None:
        return None
    return GeoShapeStyle(
        height_property=height,
        base_height_property=name(GEO_BINDING_BASE_HEIGHT_PROPERTY) if height else None,
        metres_per_unit=metres_per_unit if height and metres_per_unit else 1.0,
        color_property=color,
        color_scale=scale if color else None,
    )


def rename_geo_binding_property(
    config: Mapping[str, Any] | None,
    *,
    old_property: str,
    new_property: str,
) -> dict[str, Any] | None:
    """Carry a binding across a property rename, or ``None`` when unaffected.

    A property rename rewrites the declaration and every entity's JSONB key.
    Without this the binding keeps naming the old key, every entity of the type
    silently becomes ``missing``, and the map empties with no error anywhere.
    """

    if not isinstance(config, Mapping) or not config:
        return None
    updated = dict(config)
    changed = False
    for key in (
        "lat_property",
        "lon_property",
        "geometry_property",
        GEO_BINDING_HEIGHT_PROPERTY,
        GEO_BINDING_BASE_HEIGHT_PROPERTY,
        GEO_BINDING_COLOR_PROPERTY,
    ):
        if updated.get(key) == old_property:
            updated[key] = new_property
            changed = True
    return updated if changed else None


_CACHE_KEY = "ontology_geo_bindings"


def invalidate_geo_bindings(session: Session) -> None:
    """Drop the per-session declaration cache after a type's bindings change.

    One cache carries both the static ``geo_binding`` and the location-history
    ``geo_track_binding`` of every type in the project, so one drop covers
    every write to either.
    """
    session.info.pop(_CACHE_KEY, None)


def apply_geo_binding_change(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_type: str,
    previous_binding: Mapping[str, Any] | None,
    next_binding: Mapping[str, Any] | None,
    defer_placement: bool = False,
    in_request: bool = True,
) -> None:
    """Bring a type's entities on or off the map after its binding changed.

    The one implementation of the binding transition. Every path that writes
    ``geo_binding`` -- creating or updating a type, deleting one, promoting a
    branch's copy onto Main, renaming a property the binding names -- calls
    this and nothing else, because the rule has three parts that are only
    correct together: compare structurally, drop the session cache, then place
    or unplace.

    Comparison is structural, not dict equality: :class:`GeoBinding` omits
    ``srid`` (validation pins it to 4326), so re-saving a type without touching
    its binding re-places nothing. A path that instead re-places
    unconditionally does redundant work on every save; a path that skips the
    cache drop leaves every later write in the session resolving against the
    old declaration.

    Runs in the caller's transaction and at the caller's branch scope. Placing
    a type larger than ``GEO_INLINE_PLACEMENT_LIMIT`` raises
    ``GeoPlacementTooLargeError`` out of here, which is what refuses the type
    write rather than committing a binding whose entities are silently
    unplaced.

    ``in_request=False`` is for a branch merge, which runs in a worker and must
    place the binding it promotes whatever the type's size.

    ``defer_placement`` is the caller's promise to run
    :func:`place_entity_type_page` to completion itself, and it is the ONLY way
    past that refusal. It exists because refusing outright left types above the
    cap with no route onto the map at all from inside a branch, where the ops
    backfill does not reach. It weakens nothing about unbinding: clearing a
    binding still unplaces immediately and is never deferred, because a stale
    placement renders under a binding the operator deleted, which no report
    would excuse.

    What keeps the deferred window from being silent is the per-type placement
    report, which carries each bound type's entity count alongside its
    placement counts. A type left bound with entities and nothing placed is
    visible there and is produced by nothing else, so an abandoned deferred
    pass is a legible state rather than an empty map with no explanation.
    """

    # Function-local: ``writer`` imports this module for ``GeoBinding``, and
    # the transition is the one thing here that has to reach back into it.
    from backend.modules.ontology.geo.writer import (
        place_entities_for_type,
        unplace_entities_for_type,
    )

    before = geo_binding_from_config(previous_binding)
    after = geo_binding_from_config(next_binding)
    # Any change, presentation included, must reach structures read later in
    # this transaction; only a placement change moves entities.
    invalidate_geo_bindings(session)
    if _placement_key(before) == _placement_key(after):
        return
    if after is None:
        unplace_entities_for_type(
            session,
            project_id=project_id,
            tenant_id=tenant_id,
            entity_type=entity_type,
        )
        return
    if defer_placement:
        return
    place_entities_for_type(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        entity_type=entity_type,
        binding=after,
        in_request=in_request,
    )


def _placement_key(binding: GeoBinding | None) -> tuple[Any, ...] | None:
    return binding.placement_key if binding is not None else None


@dataclass(frozen=True)
class GeoDeclarations:
    """Every type's placement declarations for one project, branch-resolved."""

    bindings: dict[str, GeoBinding]
    track_bindings: dict[str, "GeoTrackBinding"]


def geo_declarations_for_project(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> GeoDeclarations:
    """Static and location-history bindings for the project, in the checked-out branch's view.

    Read once per session per (project, tenant, branch). Every placement
    caller asks first, so an unbound project pays one narrow query per session
    and nothing else.
    """
    cache: dict[Any, GeoDeclarations] = session.info.setdefault(_CACHE_KEY, {})
    key = (project_id, tenant_id, current_project_branch_id())
    cached = cache.get(key)
    if cached is None:
        cached = _load_geo_declarations(session, project_id=project_id, tenant_id=tenant_id)
        cache[key] = cached
    return cached


def geo_bindings_for_project(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> dict[str, GeoBinding]:
    """Bound entity types for the project, in the checked-out branch's view."""
    return geo_declarations_for_project(
        session, project_id=project_id, tenant_id=tenant_id
    ).bindings


def _load_geo_declarations(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> GeoDeclarations:
    # Function-local: ``track_bindings`` imports this module for the cache.
    from backend.modules.ontology.geo.track_bindings import geo_track_binding_from_config

    # Only the four columns the declarations need: the type row also carries
    # its property list, operational config and summary card, none of which
    # this hot path should hydrate.
    stmt = select(
        EntityTypeDefinition.name,
        EntityTypeDefinition.geo_binding,
        EntityTypeDefinition.geo_track_binding,
    ).where(col(EntityTypeDefinition.project_id) == project_id)
    if tenant_id is None:
        stmt = stmt.where(col(EntityTypeDefinition.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(EntityTypeDefinition.tenant_id) == tenant_id)
    stmt = stmt.where(branch_scope_clause(EntityTypeDefinition))
    # Same tiebreak as ``crud.get_type_definition_by_name``: a branch working
    # copy wins over the Main row it replaces. Deprecated types are NOT
    # excluded -- deprecation hides a type from pickers, it does not unplace
    # the entities already typed under it.
    stmt = stmt.order_by(col(EntityTypeDefinition.project_branch_id).desc().nullslast())
    bindings: dict[str, GeoBinding] = {}
    track_bindings: dict[str, GeoTrackBinding] = {}
    # ``seen`` is separate from the result dicts on purpose: a branch working
    # copy that CLEARED a binding must shadow the Main row that still has one,
    # which keying on the results alone would get backwards.
    seen: set[str] = set()
    for name, geo_binding, geo_track_binding in session.execute(stmt):
        if name in seen:
            continue
        seen.add(name)
        binding = geo_binding_from_config(geo_binding)
        if binding is not None:
            bindings[name] = binding
        track_binding = geo_track_binding_from_config(geo_track_binding)
        if track_binding is None and binding is not None:
            track_binding = _temporal_track_binding(binding)
        if track_binding is not None:
            track_bindings[name] = track_binding
    return GeoDeclarations(bindings=bindings, track_bindings=track_bindings)


def _temporal_track_binding(binding: GeoBinding) -> "GeoTrackBinding | None":
    """The location history a temporal lat_lon binding implies.

    ``geo_binding.temporal`` says the two coordinate properties are dated
    observations, which is exactly what a ``geo_track_binding`` over the same
    two properties declares. Deriving it here, where every track and placement
    reader resolves declarations, means the type gets history placement,
    playhead tracks and coordinate-shadow exclusion without a second
    declaration that could name different properties. An explicit
    ``geo_track_binding`` always wins.
    """

    from backend.modules.ontology.geo.track_bindings import GeoTrackBinding

    if not binding.temporal or binding.lat_property is None or binding.lon_property is None:
        return None
    return GeoTrackBinding(
        kind=GEO_TRACK_BINDING_KIND_LAT_LON_SERIES,
        lat_property=binding.lat_property,
        lon_property=binding.lon_property,
    )


__all__ = [
    "GeoBinding",
    "GeoDeclarations",
    "GeoShapeStyle",
    "geo_declarations_for_project",
    "apply_geo_binding_change",
    "geo_binding_from_config",
    "geo_bindings_for_project",
    "invalidate_geo_bindings",
    "rename_geo_binding_property",
]
