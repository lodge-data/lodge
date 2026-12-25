"""Shadows for native time-series properties.

A time-series property is a timeline; a shadow is the one scalar that makes
it behave like any other property everywhere a single value is expected --
the typed sidecar, facets and property filters, colour-by, labels. DataTable
mappings write shadows during materialization
(``tabular_mapping/materialization/time_series_shadow``). Native
observations, written one governed row at a time, had none, so a person's
professional title lived only in the timeline and the map could not colour
or filter by it.

The shadow of a native series is its ``latest`` reduction as of now: the
value whose effective time (``valid_from``, else ``observed_at``) is the most
recent one not in the future; when several hold at that instant, the
shadow is all of them (``latest_report_value``). Coordinates are NOT shadowed: a type's
``geo_track_binding`` axes are paired by lineage and placed by
``geo.history_placement``, and reducing each axis on its own would join two
observations into a place neither asserted. Shadowed names are recorded on
the entity under ``_native_shadows`` so a shadow whose history is gone can
be removed rather than lingering as a curated-looking fact.

A shadow of a protected property stays protected: the database moves a
property with a read requirement into the policed protected-value store as it
is written, and that field's typed sidecar, facet and value rows are withheld
from a reader who is not cleared for it. A removed shadow of a protected
property is cleared from that store by name, because the record's public JSON
never held it. Operation-only requirements (an aggregate restriction) are
enforced by the aggregate readers through the canonical operation gate.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Iterable
from typing import Any

from sqlmodel import Session

from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.geo.track_bindings import geo_track_bindings_for_project
from backend.modules.ontology.property_values.service import (
    sync_property_values_for_entity_ids,
)
from backend.modules.ontology.timeseries.native_geo_series import (
    latest_observation_rows,
    latest_report_value,
)
from backend.modules.permissions.data_access.property_values import clear_protected_values

SHADOW_MARKER = "_native_shadows"


def shadowed_names(entity: Entity) -> frozenset[str]:
    """Properties whose value on ``entity`` is the shadow of its native history."""

    marker = (entity.properties or {}).get(SHADOW_MARKER)
    return frozenset(str(name) for name in marker) if isinstance(marker, list) else frozenset()


def apply_native_shadows(
    session: Session,
    entities: Iterable[Entity],
    *,
    property_names: Iterable[str],
) -> int:
    """Write the latest native value of ``property_names`` onto ``entities``.

    The hook every native observation writer calls once its rows are in, and
    the pass a backfill drives. Entities whose shadows changed are re-synced
    in one batch through the same property-value sync every bulk entity
    write uses, so the sidecar, facets and filters follow. Returns the number
    of entities re-synced.
    """

    names = {name for name in property_names if name}
    rows = {entity.id: entity for entity in entities}
    if not rows or not names:
        return 0
    by_scope: dict[tuple[uuid.UUID, uuid.UUID | None], list[Entity]] = defaultdict(list)
    for entity in rows.values():
        by_scope[(entity.project_id, entity.tenant_id)].append(entity)
    now = utcnow()
    changed = 0
    for (project_id, tenant_id), scoped in by_scope.items():
        track_bindings = geo_track_bindings_for_project(
            session, project_id=project_id, tenant_id=tenant_id
        )
        axes = {
            axis
            for binding in track_bindings.values()
            for axis in (binding.lat_property, binding.lon_property)
        }
        wanted = sorted(names - axes)
        if not wanted:
            continue
        at_latest: dict[tuple[uuid.UUID, str], list[Any]] = defaultdict(list)
        for row in latest_observation_rows(
            session,
            entity_ids=[entity.id for entity in scoped],
            project_id=project_id,
            tenant_id=tenant_id,
            property_names=wanted,
            as_of=now,
            per_property=True,
        ):
            at_latest[(row.entity_id, row.property_name)].append(row)
        latest: dict[uuid.UUID, dict[str, Any]] = defaultdict(dict)
        for (entity_id, name), report in at_latest.items():
            latest[entity_id][name] = latest_report_value(report)
        resync: list[uuid.UUID] = []
        cleared: dict[uuid.UUID, list[str]] = {}
        for entity in scoped:
            next_properties = _with_shadows(
                entity.properties or {}, latest.get(entity.id, {}), wanted
            )
            if next_properties is None:
                continue
            removed = sorted(
                set(entity.properties.get(SHADOW_MARKER) or [])
                - set(next_properties.get(SHADOW_MARKER) or [])
            )
            entity.properties = next_properties
            session.add(entity)
            resync.append(entity.id)
            if removed:
                cleared[entity.id] = removed
        if resync:
            session.flush()
            for entity_id, dropped in cleared.items():
                clear_protected_values(session, AssetKind.ENTITY, entity_id, dropped)
            sync_property_values_for_entity_ids(
                session, tenant_id=tenant_id, project_id=project_id, entity_ids=resync
            )
            changed += len(resync)
    return changed


def _with_shadows(
    properties: dict[str, Any],
    latest: dict[str, Any],
    wanted: list[str],
) -> dict[str, Any] | None:
    """The property bag with ``wanted`` shadows applied, or ``None`` if unchanged.

    A name with a latest value is written and recorded as a shadow; a
    recorded shadow whose history no longer yields a value is removed. A
    name that was never a shadow and has no history is left alone: that is
    someone's own value, not ours to touch.
    """

    recorded = set(properties.get(SHADOW_MARKER) or [])
    next_properties = dict(properties)
    next_recorded = set(recorded)
    for name in wanted:
        if name in latest:
            next_properties[name] = latest[name]
            next_recorded.add(name)
        elif name in recorded:
            next_properties.pop(name, None)
            next_recorded.discard(name)
    if next_recorded:
        next_properties[SHADOW_MARKER] = sorted(next_recorded)
    else:
        next_properties.pop(SHADOW_MARKER, None)
    return None if next_properties == properties else next_properties


__all__ = ["SHADOW_MARKER", "apply_native_shadows"]
