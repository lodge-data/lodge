"""Temporal relationship and observation helpers for ontology corrections."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlmodel import Session, col, select

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_timeseries_observations import (
    EntityTimeSeriesObservation,
)
from backend.modules.ontology.geo.history_placement import place_entities_from_history
from backend.modules.ontology.operations.object_state import ensure_branch_entity
from backend.modules.ontology.property_writes.write_plan import refuse_research_time
from backend.modules.ontology.source_writeback.scope import note_manual_edit
from backend.modules.ontology.timeseries.native_shadow import apply_native_shadows
from backend.modules.ontology.timeseries.observations import (
    insert_entity_timeseries_observation,
)

ParseUuid = Callable[[Any, str], uuid.UUID]
ParseEvidence = Callable[[dict[str, Any], str], str]
ResolveEntity = Callable[[uuid.UUID, str], Entity]
ResolvedRelationship = tuple[Entity, Entity, str, dict[str, Any], str]
RelationshipTemporal = tuple[str | None, str | None, bool]


@dataclass(frozen=True)
class RelationshipCorrection:
    source_id: uuid.UUID
    target_id: uuid.UUID
    relationship_type: str
    properties: dict[str, Any]
    valid_from: str | None
    valid_to: str | None
    distinct_valid_from: bool
    evidence: str


@dataclass(frozen=True)
class ObservationCorrection:
    entity_id: uuid.UUID
    property_name: str
    observed_at: datetime
    valid_from: datetime | None
    valid_to: datetime | None
    value: Any
    value_type: str
    source_locator: dict[str, Any] | None
    idempotency_key: str | None
    evidence: str


@dataclass(frozen=True)
class ObservationDeletion:
    observation_id: uuid.UUID
    entity_id: uuid.UUID
    property_name: str
    evidence: str


def parse_relationship_corrections(
    items: list[Any],
    *,
    parse_uuid: ParseUuid,
    parse_evidence: ParseEvidence,
) -> list[RelationshipCorrection]:
    specs: list[RelationshipCorrection] = []
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            raise ValueError(f"relationship_upserts[{index}] must be an object")
        source_id = parse_uuid(
            item.get("from_entity_id"),
            f"relationship_upserts[{index}].from_entity_id",
        )
        target_id = parse_uuid(
            item.get("to_entity_id"),
            f"relationship_upserts[{index}].to_entity_id",
        )
        relationship_type = str(item.get("type") or "").strip().lower()
        if not relationship_type:
            raise ValueError(f"relationship_upserts[{index}].type is required")
        properties = item.get("properties") or {}
        if not isinstance(properties, dict):
            raise ValueError(f"relationship_upserts[{index}].properties must be an object")
        specs.append(
            RelationshipCorrection(
                source_id=source_id,
                target_id=target_id,
                relationship_type=relationship_type,
                properties=properties,
                valid_from=(
                    str(item["valid_from"]) if item.get("valid_from") is not None else None
                ),
                valid_to=str(item["valid_to"]) if item.get("valid_to") is not None else None,
                distinct_valid_from=bool(item.get("distinct_valid_from", False)),
                evidence=parse_evidence(item, f"relationship_upserts[{index}]"),
            )
        )
    return specs


def parse_observation_corrections(
    items: list[Any],
    *,
    parse_uuid: ParseUuid,
    parse_evidence: ParseEvidence,
) -> list[ObservationCorrection]:
    specs: list[ObservationCorrection] = []
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            raise ValueError(f"time_series_observations[{index}] must be an object")
        entity_id = parse_uuid(
            item.get("entity_id"),
            f"time_series_observations[{index}].entity_id",
        )
        property_name = str(item.get("property_name") or "").strip()
        if not property_name:
            raise ValueError(f"time_series_observations[{index}].property_name is required")
        if "value" not in item:
            raise ValueError(f"time_series_observations[{index}].value is required")
        observed_at = _datetime_field(item, "observed_at", index, required=True)
        assert observed_at is not None
        refuse_research_time(property_name, _datetime_field(item, "valid_from", index), observed_at)
        source_locator = item.get("source_locator")
        if source_locator is not None and not isinstance(source_locator, dict):
            raise ValueError(f"time_series_observations[{index}].source_locator must be an object")
        specs.append(
            ObservationCorrection(
                entity_id=entity_id,
                property_name=property_name,
                observed_at=observed_at,
                valid_from=_datetime_field(item, "valid_from", index),
                valid_to=_datetime_field(item, "valid_to", index),
                value=item["value"],
                value_type=str(item.get("value_type") or "").strip().lower(),
                source_locator=source_locator,
                idempotency_key=(
                    str(item["idempotency_key"])
                    if item.get("idempotency_key") is not None
                    else None
                ),
                evidence=parse_evidence(item, f"time_series_observations[{index}]"),
            )
        )
    return specs


def parse_observation_deletions(
    items: list[Any],
    *,
    parse_uuid: ParseUuid,
    parse_evidence: ParseEvidence,
) -> list[ObservationDeletion]:
    specs: list[ObservationDeletion] = []
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            raise ValueError(f"observation_deletions[{index}] must be an object")
        observation_id = parse_uuid(
            item.get("observation_id"),
            f"observation_deletions[{index}].observation_id",
        )
        entity_id = parse_uuid(
            item.get("entity_id"),
            f"observation_deletions[{index}].entity_id",
        )
        property_name = str(item.get("property_name") or "").strip()
        if not property_name:
            raise ValueError(f"observation_deletions[{index}].property_name is required")
        specs.append(
            ObservationDeletion(
                observation_id=observation_id,
                entity_id=entity_id,
                property_name=property_name,
                evidence=parse_evidence(item, f"observation_deletions[{index}]"),
            )
        )
    return specs


def resolve_relationship_corrections(
    specs: list[RelationshipCorrection],
    *,
    resolve: ResolveEntity,
) -> tuple[list[ResolvedRelationship], list[RelationshipTemporal]]:
    records = [
        (
            resolve(spec.source_id, "relationship from_entity_id"),
            resolve(spec.target_id, "relationship to_entity_id"),
            spec.relationship_type,
            spec.properties,
            spec.evidence,
        )
        for spec in specs
    ]
    temporal = [(spec.valid_from, spec.valid_to, spec.distinct_valid_from) for spec in specs]
    return records, temporal


def resolve_observation_corrections(
    session: Session,
    specs: list[ObservationCorrection],
    *,
    resolve: ResolveEntity,
) -> list[tuple[Entity, ObservationCorrection]]:
    return [
        (ensure_branch_entity(session, resolve(spec.entity_id, "observation entity_id")), spec)
        for spec in specs
    ]


def resolve_observation_deletions(
    specs: list[ObservationDeletion],
    *,
    resolve: ResolveEntity,
) -> list[tuple[Entity, ObservationDeletion]]:
    return [(resolve(spec.entity_id, "observation deletion entity_id"), spec) for spec in specs]


def ensure_main_observation_deletions(specs: list[ObservationDeletion]) -> None:
    if not specs:
        return
    from backend.core.ontology.branch_scope import current_project_branch_id

    if current_project_branch_id() is not None:
        raise ValueError(
            "time-series observation deletions must target Main; "
            "branch-local observation tombstones are not supported"
        )


def _write_back(
    session: Session,
    changed: list[tuple[Entity, str, str]],
    previous: dict[uuid.UUID, dict[str, Any]],
    *,
    actor_id: uuid.UUID | None,
) -> None:
    """Write each entity's new latest value to its source cell, or refuse the correction."""
    dated: dict[uuid.UUID, dict[str, str]] = {}
    entities: dict[uuid.UUID, Entity] = {}
    for entity, property_name, value_type in changed:
        entities[entity.id] = entity
        dated.setdefault(entity.id, {})[property_name] = value_type
    for entity_id, names in dated.items():
        note_manual_edit(
            session,
            entities[entity_id],
            flat=None,
            dated=names,
            previous=previous[entity_id],
            actor_id=actor_id,
        )


def write_observation_corrections(
    session: Session,
    records: list[tuple[Entity, ObservationCorrection]],
    *,
    actor_id: uuid.UUID,
) -> tuple[list[dict[str, Any]], set[uuid.UUID]]:
    written: list[dict[str, Any]] = []
    targets: set[uuid.UUID] = set()
    value_type_cache: dict[tuple[uuid.UUID, str], str] = {}
    previous = {entity.id: dict(entity.properties or {}) for entity, _ in records}
    for entity, spec in records:
        observation, created = insert_entity_timeseries_observation(
            session,
            entity=entity,
            property_name=spec.property_name,
            observed_at=spec.observed_at,
            valid_from=spec.valid_from,
            valid_to=spec.valid_to,
            value=spec.value,
            value_type=spec.value_type,
            evidence=spec.evidence,
            source_locator=spec.source_locator,
            idempotency_key=spec.idempotency_key,
            actor_id=actor_id,
            value_type_cache=value_type_cache,
        )
        written.append(
            {
                "entity_id": str(entity.id),
                "property_name": spec.property_name,
                "observation_id": str(observation.id),
                "created": created,
            }
        )
        targets.add(entity.id)
    # A new latest value is the property's shadow everywhere a scalar is read,
    # and a new latest place is the static map's placement.
    apply_native_shadows(
        session,
        (entity for entity, _ in records),
        property_names=(spec.property_name for _, spec in records),
    )
    place_entities_from_history(
        session,
        (entity for entity, _ in records),
        property_names=(spec.property_name for _, spec in records),
    )
    _write_back(
        session,
        [(entity, spec.property_name, spec.value_type) for entity, spec in records],
        previous,
        actor_id=actor_id,
    )
    return written, targets


def delete_observation_corrections(
    session: Session,
    records: list[tuple[Entity, ObservationDeletion]],
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID | None,
) -> tuple[list[dict[str, Any]], set[uuid.UUID]]:
    """Delete exact native observations after project-scoped validation."""

    deleted: list[dict[str, Any]] = []
    targets: set[uuid.UUID] = set()
    previous = {entity.id: dict(entity.properties or {}) for entity, _ in records}
    changed: list[tuple[Entity, str, str]] = []
    for entity, spec in records:
        statement = (
            select(EntityTimeSeriesObservation)
            .where(EntityTimeSeriesObservation.id == spec.observation_id)
            .where(EntityTimeSeriesObservation.project_id == project_id)
            .where(EntityTimeSeriesObservation.entity_id == entity.id)
            .where(EntityTimeSeriesObservation.property_name == spec.property_name)
        )
        if tenant_id is None:
            statement = statement.where(col(EntityTimeSeriesObservation.tenant_id).is_(None))
        else:
            statement = statement.where(col(EntityTimeSeriesObservation.tenant_id) == tenant_id)
        observation = session.exec(statement).one_or_none()
        if observation is None:
            raise ValueError(
                f"observation deletion {spec.observation_id} does not identify a matching "
                f"{spec.property_name!r} observation in this project"
            )
        changed.append((entity, spec.property_name, observation.value_type))
        session.delete(observation)
        deleted.append(
            {
                "entity_id": str(entity.id),
                "property_name": spec.property_name,
                "observation_id": str(observation.id),
            }
        )
        targets.add(entity.id)
    if records:
        apply_native_shadows(
            session,
            (entity for entity, _ in records),
            property_names=(spec.property_name for _, spec in records),
        )
        place_entities_from_history(
            session,
            (entity for entity, _ in records),
            property_names=(spec.property_name for _, spec in records),
        )
        _write_back(session, changed, previous, actor_id=actor_id)
    return deleted, targets


def resolve_and_delete_observation_corrections(
    session: Session,
    specs: list[ObservationDeletion],
    *,
    resolve: ResolveEntity,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID | None,
) -> tuple[list[dict[str, Any]], set[uuid.UUID], list[dict[str, str]]]:
    records = resolve_observation_deletions(specs, resolve=resolve)
    deleted, targets = delete_observation_corrections(
        session,
        records,
        project_id=project_id,
        tenant_id=tenant_id,
        actor_id=actor_id,
    )
    audit = [
        {
            "observation_id": str(spec.observation_id),
            "entity_id": str(spec.entity_id),
            "property_name": spec.property_name,
            "evidence": spec.evidence,
        }
        for spec in specs
    ]
    return deleted, targets, audit


def _datetime_field(
    item: dict[str, Any],
    name: str,
    index: int,
    *,
    required: bool = False,
) -> datetime | None:
    raw = item.get(name)
    if raw is None and not required:
        return None
    try:
        return datetime.fromisoformat(str(raw or "").replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(
            f"time_series_observations[{index}].{name} must be an ISO datetime"
        ) from exc


__all__ = [
    "parse_observation_corrections",
    "parse_observation_deletions",
    "parse_relationship_corrections",
    "ensure_main_observation_deletions",
    "resolve_observation_deletions",
    "resolve_observation_corrections",
    "delete_observation_corrections",
    "resolve_and_delete_observation_corrections",
    "resolve_relationship_corrections",
    "write_observation_corrections",
]
