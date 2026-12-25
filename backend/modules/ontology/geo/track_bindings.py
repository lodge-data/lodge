"""Resolving a project's declared MOTION bindings, branch-correctly.

``entity_type_definitions.geo_track_binding`` is the declaration; this turns it
into the small immutable shape the track reader consumes, and answers "which
types in this project move" without every caller re-deriving the branch overlay.

Sibling of :mod:`backend.modules.ontology.geo.bindings`, which does the same for
``geo_binding``. The two are kept apart rather than merged because they answer
different questions -- where an entity IS versus how it MOVED -- and because
motion is read straight out of the source at query time, so there is no
track sidecar to keep current. The one thing a track-binding change does
re-place is the STATIC row: a type whose ``geo_binding`` places from its
location history (see ``history_positions``) gains or loses that history
here, and :func:`apply_geo_track_binding_change` runs the same placement
transition a fresh static binding would.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from sqlmodel import Session

from backend.models.knowledge.entity_type_definitions import (
    GEO_TRACK_BINDING_KIND_LAT_LON_SERIES,
    GEO_TRACK_BINDING_KINDS,
)
from backend.modules.ontology.geo.bindings import (
    geo_declarations_for_project,
    invalidate_geo_bindings,
)


@dataclass(frozen=True)
class GeoTrackBinding:
    """One entity type's declared route from time-series properties to a path.

    ``path_property`` is the optional second tier: when the source shipped real
    road geometry alongside each observation, the reader returns that instead of
    a straight hop between pings. ``srid`` is deliberately absent -- validation
    pins it to 4326, so it can never change what gets drawn.
    """

    kind: str
    lat_property: str
    lon_property: str
    path_property: str | None = None


def geo_track_binding_from_config(config: Mapping[str, Any] | None) -> GeoTrackBinding | None:
    """Parse a stored ``geo_track_binding``, or ``None`` when the type is static.

    Tolerant of a malformed stored value (returns ``None``) rather than raising,
    for the same reason ``geo_binding_from_config`` is: ``validate_geo_track_binding``
    is the gate on the way in, and a row that somehow holds a shape this cannot
    read must yield no track, not break the request.
    """

    if not isinstance(config, Mapping) or not config:
        return None
    kind = config.get("kind")
    if kind not in GEO_TRACK_BINDING_KINDS:
        return None
    if kind != GEO_TRACK_BINDING_KIND_LAT_LON_SERIES:
        return None
    lat_property = config.get("lat_property")
    lon_property = config.get("lon_property")
    if not isinstance(lat_property, str) or not lat_property:
        return None
    if not isinstance(lon_property, str) or not lon_property:
        return None
    if lat_property == lon_property:
        # Both axes on one column draws every asset along the 45-degree
        # diagonal, which looks like a map and is not one.
        return None
    path_property = config.get("path_property")
    if not isinstance(path_property, str) or not path_property:
        path_property = None
    return GeoTrackBinding(
        kind=kind,
        lat_property=lat_property,
        lon_property=lon_property,
        path_property=path_property,
    )


def geo_track_bindings_for_project(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> dict[str, GeoTrackBinding]:
    """Moving entity types for the project, in the checked-out branch's view.

    Empty when nothing in the project moves. Served from the same per-session
    declarations cache as ``geo_bindings_for_project``: the placement writer
    asks on every entity write.
    """
    return geo_declarations_for_project(
        session, project_id=project_id, tenant_id=tenant_id
    ).track_bindings


def apply_geo_track_binding_change(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_type: str,
    static_binding: Mapping[str, Any] | None,
    previous_binding: Mapping[str, Any] | None,
    next_binding: Mapping[str, Any] | None,
    defer_placement: bool = False,
) -> None:
    """Re-place a type's entities when its location-history declaration changed.

    Compared structurally, so a no-op re-save places nothing. Only a type
    with a static binding has anything to re-place: its rows come from the
    history this binding names, and the transition is the ordinary static one
    with an empty "previous" so the pass, its size guard and its deferral
    all apply exactly as they do for a fresh binding.
    """

    invalidate_geo_bindings(session)
    if not static_binding:
        return
    if geo_track_binding_from_config(previous_binding) == geo_track_binding_from_config(
        next_binding
    ):
        return
    from backend.modules.ontology.geo.bindings import apply_geo_binding_change

    apply_geo_binding_change(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        entity_type=entity_type,
        previous_binding={},
        next_binding=static_binding,
        defer_placement=defer_placement,
    )


__all__ = [
    "GeoTrackBinding",
    "apply_geo_track_binding_change",
    "geo_track_binding_from_config",
    "geo_track_bindings_for_project",
]
