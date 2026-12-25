"""Branch-ledger recording for relationship cleanup."""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Iterator, Sequence
from typing import TypeVar

from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import (
    current_project_branch_id,
    exact_branch_scope_clause,
)
from backend.models.knowledge.entities import EntityRelationship
from backend.models.project_branches import ProjectBranchChange
from backend.modules.ontology.tabular_mapping.materialization.progress import (
    add_stage_sample,
    start_stage,
)
from backend.modules.project_branches.branches import record_branch_changes_bulk

_CHUNK_SIZE = 5_000
_T = TypeVar("_T")


def record_branch_relationship_deletions(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    relationship_ids: set[uuid.UUID],
    stage_timings: dict[str, float] | None = None,
) -> None:
    """Make branch edge cleanup visible to staging before deleting rows."""

    branch_id = current_project_branch_id()
    if branch_id is None or not relationship_ids:
        return
    for id_chunk in _chunks(relationship_ids, _CHUNK_SIZE):
        edge_lookup_started = start_stage() if stage_timings is not None else None
        relationship_stmt = select(
            EntityRelationship.id,
            EntityRelationship.relationship_type,
            EntityRelationship.from_entity_id,
            EntityRelationship.to_entity_id,
        ).where(
            col(EntityRelationship.project_id) == project_id,
            col(EntityRelationship.id).in_(id_chunk),
            exact_branch_scope_clause(EntityRelationship),
        )
        relationship_stmt = (
            relationship_stmt.where(col(EntityRelationship.tenant_id).is_(None))
            if tenant_id is None
            else relationship_stmt.where(col(EntityRelationship.tenant_id) == tenant_id)
        )
        relationships = session.execute(relationship_stmt).all()
        if stage_timings is not None and edge_lookup_started is not None:
            add_stage_sample(
                stage_timings,
                "delete_relationship_outputs.branch_marker_edge_lookup",
                edge_lookup_started,
                items=len(relationships),
            )
        marker_lookup_started = start_stage() if stage_timings is not None else None
        existing_changes = {
            resource_id: (logical_resource_id, details)
            for resource_id, logical_resource_id, details in session.execute(
                select(
                    ProjectBranchChange.resource_id,
                    ProjectBranchChange.logical_resource_id,
                    ProjectBranchChange.details,
                ).where(
                    ProjectBranchChange.branch_id == branch_id,
                    ProjectBranchChange.project_id == project_id,
                    ProjectBranchChange.resource_kind == "relationship",
                    col(ProjectBranchChange.resource_id).in_(id_chunk),
                )
            ).all()
        }
        if stage_timings is not None and marker_lookup_started is not None:
            add_stage_sample(
                stage_timings,
                "delete_relationship_outputs.branch_marker_existing_lookup",
                marker_lookup_started,
                items=len(existing_changes),
            )
        marker_upsert_started = start_stage() if stage_timings is not None else None
        record_branch_changes_bulk(
            session,
            project_id=project_id,
            tenant_id=tenant_id,
            rows=[
                {
                    "resource_kind": "relationship",
                    "resource_id": relationship_id,
                    "logical_resource_id": existing_changes.get(
                        relationship_id, (relationship_id, {})
                    )[0],
                    "display_name": relationship_type,
                    "change_type": "deleted",
                    "details": {
                        **(existing_changes.get(relationship_id, (relationship_id, {}))[1] or {}),
                        "from_entity_id": from_entity_id,
                        "to_entity_id": to_entity_id,
                        "relationship_type": relationship_type,
                    },
                }
                for relationship_id, relationship_type, from_entity_id, to_entity_id in (
                    relationships
                )
            ],
        )
        if stage_timings is not None and marker_upsert_started is not None:
            add_stage_sample(
                stage_timings,
                "delete_relationship_outputs.branch_marker_bulk_upsert",
                marker_upsert_started,
                items=len(relationships),
            )


def record_visible_branch_relationship_deletions(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    relationships: Sequence[EntityRelationship],
) -> None:
    """Record deletion of already-resolved inherited or branch-owned edges."""

    branch_id = current_project_branch_id()
    if branch_id is None or not relationships:
        return
    branch_resource_ids = {
        relationship.id
        for relationship in relationships
        if relationship.project_branch_id == branch_id
    }
    existing_changes = {
        resource_id: (logical_resource_id, details)
        for resource_id, logical_resource_id, details in session.execute(
            select(
                ProjectBranchChange.resource_id,
                ProjectBranchChange.logical_resource_id,
                ProjectBranchChange.details,
            ).where(
                ProjectBranchChange.branch_id == branch_id,
                ProjectBranchChange.project_id == project_id,
                ProjectBranchChange.resource_kind == "relationship",
                col(ProjectBranchChange.resource_id).in_(branch_resource_ids),
            )
        ).all()
    }
    record_branch_changes_bulk(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        rows=[
            {
                "resource_kind": "relationship",
                "resource_id": relationship.id,
                "logical_resource_id": existing_changes.get(relationship.id, (relationship.id, {}))[
                    0
                ],
                "display_name": relationship.relationship_type,
                "change_type": "deleted",
                "details": {
                    **(existing_changes.get(relationship.id, (relationship.id, {}))[1] or {}),
                    "from_entity_id": relationship.from_entity_id,
                    "to_entity_id": relationship.to_entity_id,
                    "relationship_type": relationship.relationship_type,
                },
            }
            for relationship in relationships
        ],
    )


def _chunks(values: Iterable[_T], size: int) -> Iterator[list[_T]]:
    batch: list[_T] = []
    for value in values:
        batch.append(value)
        if len(batch) >= size:
            yield batch
            batch = []
    if batch:
        yield batch


__all__ = [
    "record_branch_relationship_deletions",
    "record_visible_branch_relationship_deletions",
]
