"""Undo a project's physical merges from their merge-history snapshots."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import datetime
from typing import Any

from sqlmodel import Session, col, select

from backend.core.ontology.registry.core import restore_entity_from_merge_snapshot
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_resolution_decisions import EntityMergeHistory
from backend.modules.ontology.identity_resolution.runs.reset_maintenance import (
    reset_checkpoint,
    where_tenant,
)
from backend.modules.ontology.property_values.service import sync_entity_property_values


def restore_physical_merges(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    checkpoint: Callable[[], None] | None,
    kept_decision_ids: set[uuid.UUID],
) -> int:
    """Undo every physical merge except those of a kept human decision.

    Snapshots are restored newest first, so undoing a merge that touched an
    entity a kept merge also touched would overwrite the kept merge's folded
    state. That entanglement refuses the reset instead of guessing.
    """

    histories = list(
        session.exec(
            where_tenant(
                select(EntityMergeHistory)
                .where(col(EntityMergeHistory.project_id) == project_id)
                .order_by(col(EntityMergeHistory.merged_at).desc()),
                EntityMergeHistory,
                tenant_id,
            )
        )
    )
    kept = [history for history in histories if history.decision_id in kept_decision_ids]
    histories = [history for history in histories if history.decision_id not in kept_decision_ids]
    kept_entities = {
        entity_id
        for history in kept
        for entity_id in (history.keeper_entity_id, history.retired_entity_id)
        if entity_id is not None
    }
    entangled = [
        history
        for history in histories
        if {history.keeper_entity_id, history.retired_entity_id} & kept_entities
    ]
    if entangled:
        raise RuntimeError(
            f"{len(entangled)} merge(s) the reset must undo touch entities that kept human "
            f"merges also touch (first: merge history {entangled[0].id}); undoing them would "
            "overwrite the human merges. Confirm discarding the human decisions to reset."
        )
    for history in histories:
        reset_checkpoint(checkpoint)
        keeper = (
            session.get(Entity, history.keeper_entity_id)
            if history.keeper_entity_id is not None
            else None
        )
        if keeper is None:
            keeper_id = _snapshot_uuid(history.keeper_entity_snapshot_before, "id")
            keeper = session.get(Entity, keeper_id) if keeper_id is not None else None
        if keeper is None:
            raise RuntimeError(f"physical merge {history.id} has no restorable keeper")
        _apply_entity_snapshot(keeper, history.keeper_entity_snapshot_before)
        session.add(keeper)
        session.flush()
        sync_entity_property_values(session, keeper)
        retired = session.get(Entity, history.retired_entity_id)
        if retired is None:
            retired = _entity_from_snapshot(
                session,
                history.retired_entity_snapshot_before,
            )
        else:
            _apply_entity_snapshot(retired, history.retired_entity_snapshot_before)
        session.add(retired)
        session.flush()
        sync_entity_property_values(session, retired)
        session.delete(history)
    session.flush()
    return len(histories)


def _entity_from_snapshot(session: Session, snapshot: dict[str, Any]) -> Entity:
    entity_id = _snapshot_uuid(snapshot, "id")
    project_id = _snapshot_uuid(snapshot, "project_id")
    if entity_id is None or project_id is None:
        raise RuntimeError("physical merge snapshot is missing entity identity")
    properties = dict(snapshot.get("properties") or {})
    tabular = dict(properties.get("_tabular") or {})
    source_asset_id = _optional_uuid(tabular.get("datatable_id"))
    source_mapping_id = _optional_uuid(tabular.get("mapping_id"))
    exemplar = None
    if source_mapping_id is not None:
        exemplar = session.exec(
            select(Entity)
            .where(col(Entity.project_id) == project_id)
            .where(col(Entity.source_mapping_id) == source_mapping_id)
            .limit(1)
        ).first()
    aliases = [str(value) for value in snapshot.get("aliases") or []]
    source_documents = [str(value) for value in snapshot.get("source_documents") or []]
    archived_at = snapshot.get("archived_at")
    return restore_entity_from_merge_snapshot(
        session,
        entity_id=entity_id,
        project_id=project_id,
        tenant_id=_optional_uuid(snapshot.get("tenant_id")),
        entity_type=str(snapshot.get("entity_type") or "entity"),
        canonical_name=str(snapshot.get("canonical_name") or entity_id),
        aliases=aliases,
        properties=properties,
        mention_count=int(snapshot.get("mention_count") or 0),
        source_documents=source_documents,
        context_summary=str(snapshot.get("context_summary") or ""),
        archived_at=datetime.fromisoformat(str(archived_at)) if archived_at else None,
        source_asset_kind="datatable" if source_asset_id is not None else None,
        source_asset_id=source_asset_id,
        source_mapping_id=source_mapping_id,
        source_identity_key=str(tabular.get("row_key") or "") or None,
        source_materialization_id=(
            exemplar.source_materialization_id if exemplar is not None else None
        ),
        projection_run_id=exemplar.projection_run_id if exemplar is not None else None,
        projector_id=exemplar.projector_id if exemplar is not None else None,
        write_scope=exemplar.write_scope if exemplar is not None else None,
    )


def _apply_entity_snapshot(entity: Entity, snapshot: dict[str, Any]) -> None:
    entity.entity_type = str(snapshot.get("entity_type") or entity.entity_type)
    entity.canonical_name = str(snapshot.get("canonical_name") or entity.canonical_name)
    entity.aliases = [str(value) for value in snapshot.get("aliases") or []]
    entity.properties = dict(snapshot.get("properties") or {})
    entity.mention_count = int(snapshot.get("mention_count") or 0)
    entity.source_documents = [str(value) for value in snapshot.get("source_documents") or []]
    entity.context_summary = str(snapshot.get("context_summary") or "")
    archived_at = snapshot.get("archived_at")
    entity.archived_at = datetime.fromisoformat(str(archived_at)) if archived_at else None


def _snapshot_uuid(snapshot: dict[str, Any], key: str) -> uuid.UUID | None:
    return _optional_uuid(snapshot.get(key))


def _optional_uuid(value: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value)) if value else None
    except (TypeError, ValueError):
        return None


__all__ = ["restore_physical_merges"]
