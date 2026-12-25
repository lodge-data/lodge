"""Atomic operator-selected entity merge batches."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_resolution_decisions import is_human_cannot_link
from backend.modules.ontology.resolution.cannot_link_guard import (
    CannotLinkOverride,
    merge_conflicts,
    record_override,
    require_named_conflicts,
    require_overridden,
)
from backend.modules.ontology.resolution.decision_activation import apply_accepted_decisions
from backend.modules.ontology.resolution.decision_errors import (
    InvalidResolutionDecisionError,
)
from backend.modules.ontology.resolution.decision_merge import (
    AcceptedResolutionDecision,
    accept_decision,
)
from backend.modules.ontology.resolution.decision_proposals import (
    record_manual_merge_decision,
)


@dataclass(frozen=True)
class ManualMergeBatchResult:
    keeper: Entity
    merges: list[AcceptedResolutionDecision]


def merge_entity_batch(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    keeper_entity_id: uuid.UUID,
    duplicate_entity_ids: list[uuid.UUID],
    actor_id: uuid.UUID | None,
    canonical_name: str | None,
    note: str | None,
    override: CannotLinkOverride | None = None,
) -> ManualMergeBatchResult:
    """Merge all duplicates into one keeper in the current transaction.

    Each pair becomes an accepted decision naming the keeper, and one revision
    applies them together. The duplicates stay as archived members of the
    keeper. Every human cannot-link among the selected entities (keeper and
    duplicates, including what each already absorbed) is reported together
    before anything is written, so one override can name them all.
    """

    unique_duplicate_ids = list(dict.fromkeys(duplicate_entity_ids))
    if len(unique_duplicate_ids) != len(duplicate_entity_ids):
        raise InvalidResolutionDecisionError("duplicate_entity_ids contains duplicates")
    if keeper_entity_id in unique_duplicate_ids:
        raise InvalidResolutionDecisionError("keeper cannot also be a duplicate")

    keeper = session.get(Entity, keeper_entity_id)
    duplicates = [session.get(Entity, entity_id) for entity_id in unique_duplicate_ids]
    if keeper is None or any(entity is None for entity in duplicates):
        raise InvalidResolutionDecisionError("one or more selected entities no longer exist")
    resolved_duplicates = [entity for entity in duplicates if entity is not None]

    for entity in [keeper, *resolved_duplicates]:
        if entity.project_id != project_id or entity.tenant_id != tenant_id:
            raise InvalidResolutionDecisionError("selected entity belongs to another project")
        if entity.archived_at is not None:
            raise InvalidResolutionDecisionError("archived entities cannot be merged")
        if entity.entity_type != keeper.entity_type:
            raise InvalidResolutionDecisionError("all selected entities must have the same type")

    conflicts = merge_conflicts(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        entity_type_name=keeper.entity_type,
        entity_ids={keeper.id, *(entity.id for entity in resolved_duplicates)},
    )
    require_overridden(conflicts, override)
    require_named_conflicts(conflicts, override)
    original_keeper_id = keeper.id

    merges: list[AcceptedResolutionDecision] = []
    for duplicate in resolved_duplicates:
        decision = record_manual_merge_decision(
            session,
            project_id=project_id,
            tenant_id=tenant_id,
            duplicate_entity=duplicate,
            keeper_entity=keeper,
            note=note,
            override=override,
        )
        accepted = accept_decision(
            session,
            decision_id=decision.id,
            tenant_id=tenant_id,
            keeper_entity_id=keeper.id,
            actor_id=actor_id,
            note=note or "manual merge batch",
            canonical_name=canonical_name,
            override=override,
        )
        merges.append(accepted)
        # Copy-on-write gives the keeper a branch-local id. Subsequent merges
        # in the same batch must target that row and the API must return it.
        keeper = accepted.keeper

    if override is not None:
        # Each pair's merge audits the cannot-links it crosses. One the pair
        # checks could not see (a branch working copy renames the keeper
        # mid-batch) is still in force here; retire and audit it now.
        for conflict in conflicts:
            if is_human_cannot_link(conflict.decision):
                record_override(
                    session,
                    conflict,
                    override=override,
                    keeper_entity_id=original_keeper_id,
                    duplicate_entity_id=next(
                        entity_id
                        for entity_id in conflict.entity_ids
                        if entity_id != original_keeper_id
                    ),
                    supersede=True,
                )
    apply_accepted_decisions(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        decision_ids=[merge.decision.id for merge in merges],
        actor_id=actor_id,
        label=f"Manual merge batch ({len(merges)} decisions)",
    )
    session.refresh(keeper)
    return ManualMergeBatchResult(keeper=keeper, merges=merges)


__all__ = ["ManualMergeBatchResult", "merge_entity_batch"]
