"""What a caller may see of a time-series snapshot, decided in one place.

Row-level security already withholds the observations of a record the caller
cannot read, and protected series properties the caller is not cleared
for; values served from shared caches get the same per-property refusal here.
A non-read operation (an aggregate, an export, an agent context) and a public
read additionally drop the properties that operation may not use, and the
whole record when the record itself is refused. Every snapshot route,
single or batch, renders through :func:`visible_snapshot_values` so the rule
cannot drift between them.
"""

from __future__ import annotations

import dataclasses
import uuid
from collections.abc import Collection
from typing import Any, Sequence

from sqlalchemy import text
from sqlmodel import Session

from backend.modules.assets.types import AssetKind
from backend.modules.ontology.timeseries.read_inputs import TimeSeriesEntity
from backend.modules.ontology.timeseries.snapshot import EntityTimeSeriesSnapshot
from backend.modules.permissions.data_access.record_admission import (
    operation_denials,
    required_operations,
)
from backend.modules.permissions.data_access.rules import AccessOperation

# HTTP status for each ``TimeSeriesReadError.kind``; shared by every route
# that surfaces one so a new kind cannot degrade to 500 on one of them.
TIMESERIES_ERROR_STATUS: dict[str, int] = {
    "bad_request": 400,
    "not_found": 404,
    "gone": 410,
    "query_failed": 500,
}


def visible_snapshot_values(
    session: Session,
    *,
    entities: Sequence[TimeSeriesEntity],
    snapshots: list[EntityTimeSeriesSnapshot],
    operation: AccessOperation = "read",
) -> dict[uuid.UUID, list[dict[str, Any]]]:
    """Snapshot values per entity after the operation's requirements."""

    readable = visible_timeseries_properties(
        session,
        entities=entities,
        properties={
            snapshot.entity_id: {value.property_name: value.value for value in snapshot.values}
            for snapshot in snapshots
        },
        operation=operation,
    )
    return {
        snapshot.entity_id: [
            {
                **dataclasses.asdict(value),
                "value": readable[snapshot.entity_id][value.property_name],
            }
            for value in snapshot.values
            if value.property_name in readable[snapshot.entity_id]
        ]
        for snapshot in snapshots
    }


_PROTECTED_VALUE_HOLDERS = text(
    "SELECT target_id, property_name FROM lodge_hidden_properties('entity',CAST(:ids AS uuid[]))"
)


def _denials(
    session: Session, entities: Sequence[TimeSeriesEntity], operation: AccessOperation
) -> dict[uuid.UUID, frozenset[str]]:
    """Refused fields per entity for ``operation``; one probe per project and kind.

    Values can come from shared caches computed over every record, not from the
    caller's policed observation rows. Live and cached reads both withhold each uncleared
    property while keeping unrelated series available.
    """

    ids = list(dict.fromkeys(entity.id for entity in entities))
    if not ids:
        return {}
    denied: dict[uuid.UUID, frozenset[str]] = {}
    for holder, name in session.execute(_PROTECTED_VALUE_HOLDERS, {"ids": ids}):
        denied[holder] = denied.get(holder, frozenset()) | {name}
    if not required_operations(operation):
        return denied
    by_project: dict[uuid.UUID, list[uuid.UUID]] = {}
    for entity in entities:
        by_project.setdefault(entity.project_id, []).append(entity.id)
    for project_id, project_ids in by_project.items():
        for target, names in operation_denials(
            session, project_id, AssetKind.ENTITY, project_ids, operation
        ).items():
            denied[target] = denied.get(target, frozenset()) | names
    return denied


def visible_timeseries_properties(
    session: Session,
    *,
    entities: Sequence[TimeSeriesEntity],
    properties: dict[uuid.UUID, dict[str, Any]],
    operation: AccessOperation = "read",
) -> dict[uuid.UUID, dict[str, Any]]:
    """Values or whole histories per entity, minus fields ``operation`` may not use.

    A record refused for the operation as a whole contributes nothing.
    """

    denied = _denials(session, entities, operation)
    visible: dict[uuid.UUID, dict[str, Any]] = {}
    for entity_id, values in properties.items():
        refused = denied.get(entity_id, frozenset())
        visible[entity_id] = (
            {} if "" in refused else {k: v for k, v in values.items() if k not in refused}
        )
    return visible


def visible_timeseries_property_names(
    session: Session,
    *,
    entities: Sequence[TimeSeriesEntity],
    property_names: Collection[str],
    operation: AccessOperation = "aggregate",
) -> dict[uuid.UUID, set[str]]:
    """Return names whose values may be used for ``operation``, per entity."""

    denied = _denials(session, entities, operation)
    allowed: dict[uuid.UUID, set[str]] = {}
    for entity in entities:
        refused = denied.get(entity.id, frozenset())
        allowed[entity.id] = (
            set() if "" in refused else {name for name in property_names if name not in refused}
        )
    return allowed


__all__ = [
    "TIMESERIES_ERROR_STATUS",
    "visible_snapshot_values",
    "visible_timeseries_properties",
    "visible_timeseries_property_names",
]
