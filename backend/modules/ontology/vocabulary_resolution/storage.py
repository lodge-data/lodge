"""Persistence helpers for raw ontology observations and source watchers."""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass, field
from typing import Any, cast

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlmodel import Session

from backend.models.base import utcnow
from backend.models.knowledge.ontology_resolution_observations import (
    WATCHER_FRESH,
    OntologyRawObservation,
    OntologySourceWatcher,
)
from backend.modules.ontology.vocabulary_resolution.service import ResolutionKind, ResolutionResult


@dataclass(frozen=True)
class RawObservationInput:
    """Source-grounded raw vocabulary observation from extraction."""

    observation_kind: ResolutionKind
    raw_name: str
    source_asset_kind: str
    source_asset_id: uuid.UUID
    raw_value: dict[str, Any] | None = None
    value_type: str | None = None
    context: str = ""
    table_path: str | None = None
    nearby_labels: list[str] = field(default_factory=list)
    entity_type_name: str | None = None
    from_entity_type: str | None = None
    to_entity_type: str | None = None
    source_locator: dict[str, Any] | None = None
    source_materialization_id: uuid.UUID | None = None
    materialization_run_id: uuid.UUID | None = None
    projection_run_id: uuid.UUID | None = None
    extractor: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class SourceWatcherInput:
    """Resolved source-backed target that should follow source freshness."""

    source_asset_kind: str
    source_asset_id: uuid.UUID
    target_kind: str
    source_locator: dict[str, Any] | None = None
    observation_id: uuid.UUID | None = None
    source_materialization_id: uuid.UUID | None = None
    materialization_run_id: uuid.UUID | None = None
    target_entity_id: uuid.UUID | None = None
    target_relationship_id: uuid.UUID | None = None
    target_entity_type: str | None = None
    target_property_name: str | None = None
    target_relationship_type: str | None = None
    refresh_reason: str | None = None


def record_raw_observation(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    observation: RawObservationInput,
    resolution: ResolutionResult,
) -> OntologyRawObservation:
    row = OntologyRawObservation(
        tenant_id=tenant_id,
        project_id=project_id,
        observation_kind=observation.observation_kind,
        raw_name=observation.raw_name,
        normalized_name=resolution.normalized_name,
        raw_value=observation.raw_value,
        value_type=observation.value_type,
        context=observation.context,
        table_path=observation.table_path,
        nearby_labels=observation.nearby_labels,
        entity_type_name=observation.entity_type_name,
        from_entity_type=observation.from_entity_type,
        to_entity_type=observation.to_entity_type,
        source_asset_kind=observation.source_asset_kind,
        source_asset_id=observation.source_asset_id,
        source_locator=observation.source_locator,
        source_materialization_id=observation.source_materialization_id,
        materialization_run_id=observation.materialization_run_id,
        projection_run_id=observation.projection_run_id,
        canonical_target_kind=resolution.kind if resolution.resolved else None,
        canonical_entity_type=resolution.canonical_entity_type,
        canonical_property_name=resolution.canonical_property_name,
        canonical_relationship_type=resolution.canonical_relationship_type,
        resolution_status=resolution.status,
        confidence=resolution.confidence,
        candidate_summary=[candidate.to_summary() for candidate in resolution.candidates],
        cluster_key=_cluster_key(observation.observation_kind, resolution.normalized_name),
        extractor=observation.extractor,
    )
    session.add(row)
    session.flush()
    return row


def upsert_source_watcher(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    watcher: SourceWatcherInput,
) -> OntologySourceWatcher:
    locator_fingerprint = _fingerprint(watcher.source_locator or {})
    watch_key = _watch_key(
        project_id=project_id,
        source_asset_kind=watcher.source_asset_kind,
        source_asset_id=watcher.source_asset_id,
        source_locator_fingerprint=locator_fingerprint,
        target_kind=watcher.target_kind,
        target_entity_id=watcher.target_entity_id,
        target_relationship_id=watcher.target_relationship_id,
        target_entity_type=watcher.target_entity_type,
        target_property_name=watcher.target_property_name,
        target_relationship_type=watcher.target_relationship_type,
    )
    now = utcnow()
    values = {
        "id": uuid.uuid4(),
        "tenant_id": tenant_id,
        "project_id": project_id,
        "watch_key": watch_key,
        "observation_id": watcher.observation_id,
        "source_asset_kind": watcher.source_asset_kind,
        "source_asset_id": watcher.source_asset_id,
        "source_locator": watcher.source_locator,
        "source_locator_fingerprint": locator_fingerprint,
        "source_materialization_id": watcher.source_materialization_id,
        "materialization_run_id": watcher.materialization_run_id,
        "target_kind": watcher.target_kind,
        "target_entity_id": watcher.target_entity_id,
        "target_relationship_id": watcher.target_relationship_id,
        "target_entity_type": watcher.target_entity_type,
        "target_property_name": watcher.target_property_name,
        "target_relationship_type": watcher.target_relationship_type,
        "status": WATCHER_FRESH,
        "last_refreshed_at": now,
        "refresh_reason": watcher.refresh_reason,
        "created_at": now,
        "updated_at": now,
    }
    watcher_table = cast(Any, OntologySourceWatcher).__table__
    insert_stmt = pg_insert(watcher_table).values(**values)
    returning_stmt = insert_stmt.on_conflict_do_update(
        constraint="uq_ontology_source_watcher_scope",
        set_={
            "observation_id": insert_stmt.excluded.observation_id,
            "source_locator": insert_stmt.excluded.source_locator,
            "source_locator_fingerprint": insert_stmt.excluded.source_locator_fingerprint,
            "source_materialization_id": insert_stmt.excluded.source_materialization_id,
            "materialization_run_id": insert_stmt.excluded.materialization_run_id,
            "status": WATCHER_FRESH,
            "last_refreshed_at": now,
            "last_error": None,
            "refresh_reason": insert_stmt.excluded.refresh_reason,
            "updated_at": now,
        },
    ).returning(watcher_table.c.id)
    watcher_id = session.exec(returning_stmt).one()
    row = session.get(OntologySourceWatcher, watcher_id)
    if row is None:  # pragma: no cover - defensive against impossible DB state
        raise RuntimeError("ontology source watcher upsert did not return a row")
    return row


def _cluster_key(kind: str, normalized_name: str) -> str:
    return _fingerprint({"kind": kind, "name": normalized_name})[:32]


def _fingerprint(value: Any) -> str:
    payload = json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _watch_key(
    *,
    project_id: uuid.UUID,
    source_asset_kind: str,
    source_asset_id: uuid.UUID,
    source_locator_fingerprint: str,
    target_kind: str,
    target_entity_id: uuid.UUID | None,
    target_relationship_id: uuid.UUID | None,
    target_entity_type: str | None,
    target_property_name: str | None,
    target_relationship_type: str | None,
) -> str:
    return _fingerprint(
        {
            "project_id": str(project_id),
            "source_asset_kind": source_asset_kind,
            "source_asset_id": str(source_asset_id),
            "source_locator": source_locator_fingerprint,
            "target_kind": target_kind,
            "target_entity_id": str(target_entity_id) if target_entity_id else None,
            "target_relationship_id": str(target_relationship_id)
            if target_relationship_id
            else None,
            "target_entity_type": target_entity_type,
            "target_property_name": target_property_name,
            "target_relationship_type": target_relationship_type,
        }
    )


__all__ = [
    "RawObservationInput",
    "SourceWatcherInput",
    "record_raw_observation",
    "upsert_source_watcher",
]
