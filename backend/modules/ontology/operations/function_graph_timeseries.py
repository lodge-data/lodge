"""Access-checked temporal values pinned into an operation's graph input."""

from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import datetime, timezone
from typing import Any

from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.timeseries import (
    TimeSeriesReadError,
    read_entities_timeseries_snapshot,
    visible_snapshot_values,
)


def add_timeseries_snapshot(
    session: Session,
    *,
    snapshot: dict[str, Any],
    entities: dict[uuid.UUID, Entity],
    tenant_id: uuid.UUID | None,
    fields: dict[str, list[str]] | None,
    as_of: datetime | None = None,
    origin_keys: tuple[str, ...] = (),
) -> None:
    """Overlay explicitly selected timelines, retaining the complete dated evidence.

    Entity and protected-value access were checked by the graph reader on the
    run's governed session, whose row-level security also decides which
    observations are read. Temporal values pass through the same operation
    filter as snapshot APIs, and any withheld value fails the whole input.
    Missing observations replace stale scalar shadows with null, never with a
    fabricated measurement. The caller hashes and stores the augmented snapshot.
    """
    if fields is None:
        return
    selected = {
        key: frozenset(fields.get(entity.entity_type, fields.get("*", [])))
        for key, entity in entities.items()
    }
    requested = [entity for key, entity in entities.items() if selected[key]]
    if not requested:
        return
    as_of = as_of or datetime.now(timezone.utc)
    captured_refs: dict[uuid.UUID, list] = {}

    def require_source_scope(refs: dict[uuid.UUID, list]) -> None:
        if not any(
            ref.property_name in selected[entity.id]
            for entity in requested
            for ref in refs.get(entity.id, [])
        ):
            return
        from backend.core.auth.api_key_origin import current_api_key_origin
        from backend.modules.api_keys.merge_grant import keys_without_scope

        keys = set(origin_keys) | set(current_api_key_origin())
        if keys_without_scope(
            session, keys, "read:documents", project_id=requested[0].project_id, tenant_id=tenant_id
        ):
            raise OperationValidationError("An API key cannot read the function's temporal sources")

    try:
        snapshots = read_entities_timeseries_snapshot(
            session,
            entities=requested,
            tenant_id=tenant_id,
            as_of=as_of,
            property_names=frozenset().union(*(selected[entity.id] for entity in requested)),
            captured_refs=captured_refs,
            before_refs_read=require_source_scope,
        )
    except TimeSeriesReadError as exc:
        raise OperationValidationError(
            f"function temporal snapshot unavailable: {exc.detail}"
        ) from exc
    snapshots = [
        replace(
            item,
            values=[
                value for value in item.values if value.property_name in selected[item.entity_id]
            ],
        )
        for item in snapshots
    ]
    visible = visible_snapshot_values(session, entities=requested, snapshots=snapshots)
    if any(len(visible.get(item.entity_id, [])) != len(item.values) for item in snapshots):
        raise OperationValidationError(
            "function temporal snapshot includes properties outside "
            "the operation actor's read scope"
        )
    sources = set()
    for entity in requested:
        for ref in captured_refs.get(entity.id, []):
            if ref.property_name not in selected[entity.id]:
                continue
            if ref.identity_filter is not None and not isinstance(ref.identity_filter, dict):
                raise OperationValidationError("function temporal source evidence is unavailable")
            columns = {ref.timestamp_column, ref.value_column, *(ref.identity_filter or {})}
            if not all(isinstance(column, str) and column for column in columns):
                raise OperationValidationError("function temporal source evidence is unavailable")
            sources.add((str(ref.datatable_id), str(ref.mapping_id), tuple(sorted(columns))))
    snapshot["timeseries_sources"] = [
        {"datatable_id": table, "mapping_id": mapping, "columns": list(columns)}
        for table, mapping, columns in sorted(sources)
    ]
    for row in snapshot["entities"]:
        key = uuid.UUID(row["id"])
        names = selected[key]
        if not names:
            continue
        values = [
            {
                name: value.isoformat() if isinstance(value, datetime) else value
                for name, value in item.items()
            }
            for item in visible.get(key, [])
            if item["property_name"] in names
        ]
        properties = dict(row["properties"])
        for name in names:
            properties[name] = None
        properties.update({value["property_name"]: value["value"] for value in values})
        row["properties"] = properties
        row["timeseries_snapshot"] = {
            "as_of": as_of.isoformat(),
            "values": values,
        }
