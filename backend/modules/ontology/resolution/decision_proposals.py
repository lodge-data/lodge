"""Proposing reviewed entity-resolution decisions (automated and manual)."""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session

import backend.modules.ontology.resolution.helpers as helpers
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_ACCEPTED,
    RESOLUTION_DECISION_PROPOSED,
    RESOLUTION_DECISION_REJECTED,
    EntityResolutionDecision,
)
from backend.modules.ontology.resolution.cannot_link_guard import (
    CannotLinkOverride,
    merge_conflicts,
    record_override,
    require_overridden,
)
from backend.modules.ontology.resolution.decision_errors import (
    InvalidResolutionDecisionError,
)


def resolution_pair_key(first_entity_id: uuid.UUID, second_entity_id: uuid.UUID) -> str:
    """Stable unordered pair key for duplicate decisions."""

    left, right = sorted((str(first_entity_id), str(second_entity_id)))
    return f"{left}:{right}"


def record_resolution_decision_pair(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    source_entity: Entity,
    candidate_entity: Entity,
    source_kind: str,
    evidence_label: str,
    evidence_value: str,
    proposed_by_run_id: uuid.UUID | None = None,
    proposed_by_run_node_id: uuid.UUID | None = None,
    allow_cross_type: bool = False,
) -> EntityResolutionDecision:
    """Persist one governed resolution decision for a concrete entity pair.

    LLM-backed resolution uses this path so the eventual merge still goes
    through the reviewed ``EntityResolutionDecision`` state machine instead of
    mutating entities directly from an agent tool call.

    ``allow_cross_type`` opts one pair out of the type-partition guard:
    extraction splits the same real-world thing across variant types
    (Florida State as sports_team / organization / university), and those
    duplicates are only reachable by a deliberate cross-type lane. The
    decision is typed by the source entity; on accept, the keeper's type
    wins as usual.
    """

    if source_entity.project_id != project_id or candidate_entity.project_id != project_id:
        raise InvalidResolutionDecisionError("resolution pair belongs to another project")
    if source_entity.tenant_id != tenant_id or candidate_entity.tenant_id != tenant_id:
        raise InvalidResolutionDecisionError("resolution pair belongs to another tenant")
    if source_entity.entity_type != candidate_entity.entity_type and not allow_cross_type:
        raise InvalidResolutionDecisionError("resolution pair entity types differ")
    if source_entity.archived_at is not None or candidate_entity.archived_at is not None:
        raise InvalidResolutionDecisionError("archived entities cannot be proposed for resolution")

    pair_key = resolution_pair_key(source_entity.id, candidate_entity.id)
    decision = helpers.decision_for_pair(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        entity_type_name=source_entity.entity_type,
        pair_key=pair_key,
    )
    # New rows join the governing contract's keyspace ('*' in wildcard-governed
    # projects) so automated and reviewed decisions share one pair-unique
    # keyspace; an existing row keeps its keyspace, since moving it could
    # collide with a sibling row for the same pair.
    keyspace = (
        decision.entity_type_name
        if decision is not None
        else helpers.governing_decision_keyspace(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            entity_type_name=source_entity.entity_type,
        )
    )
    values: dict[str, Any] = {
        "tenant_id": tenant_id,
        "project_id": project_id,
        "entity_type_name": keyspace,
        "pair_key": pair_key,
        "source_entity_id": source_entity.id,
        "candidate_entity_id": candidate_entity.id,
        "source_entity_snapshot": helpers.entity_snapshot(source_entity),
        "candidate_entity_snapshot": helpers.entity_snapshot(candidate_entity),
        "source_kind": str(source_kind)[:64],
        "evidence_label": str(evidence_label)[:128],
        "evidence_value": str(evidence_value)[:2048],
        "proposed_by_run_id": proposed_by_run_id,
        "proposed_by_run_node_id": proposed_by_run_node_id,
    }
    if decision is None:
        decision = EntityResolutionDecision(**values)
        session.add(decision)
    elif decision.status == RESOLUTION_DECISION_ACCEPTED:
        return decision
    elif decision.status == RESOLUTION_DECISION_REJECTED and decision.protected:
        return decision
    else:
        for key, value in values.items():
            setattr(decision, key, value)
        decision.status = RESOLUTION_DECISION_PROPOSED
        decision.protected = False
        decision.decided_by = None
        decision.decided_at = None
        decision.decision_note = None
        decision.resolved_outcome = None
        decision.resolution_disposition = None
        session.add(decision)
    session.flush()
    return decision


def record_manual_merge_decision(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    duplicate_entity: Entity,
    keeper_entity: Entity,
    note: str | None = None,
    override: CannotLinkOverride | None = None,
) -> EntityResolutionDecision:
    """Create a review decision for an explicit operator-selected merge.

    A human cannot-link the merge would break raises
    :class:`ProtectedCannotLinkError` naming it, unless ``override`` is a
    person's explicit decision naming it. An overridden cannot-link on the pair
    itself becomes this merge's decision; one between other members of the two
    components is superseded. Both are audited.
    """

    if duplicate_entity.id == keeper_entity.id:
        raise InvalidResolutionDecisionError("manual merge requires two different entities")
    if duplicate_entity.project_id != project_id or keeper_entity.project_id != project_id:
        raise InvalidResolutionDecisionError("manual merge pair belongs to another project")
    if duplicate_entity.tenant_id != tenant_id or keeper_entity.tenant_id != tenant_id:
        raise InvalidResolutionDecisionError("manual merge pair belongs to another tenant")
    if duplicate_entity.entity_type != keeper_entity.entity_type:
        raise InvalidResolutionDecisionError(
            "manual merge endpoints must have the same entity type"
        )
    if duplicate_entity.archived_at is not None or keeper_entity.archived_at is not None:
        raise InvalidResolutionDecisionError("archived entities cannot be manually merged")

    pair_key = resolution_pair_key(duplicate_entity.id, keeper_entity.id)
    conflicts = merge_conflicts(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        entity_type_name=keeper_entity.entity_type,
        entity_ids={duplicate_entity.id, keeper_entity.id},
    )
    require_overridden(conflicts, override)
    decision = helpers.decision_for_pair(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        entity_type_name=keeper_entity.entity_type,
        pair_key=pair_key,
    )
    if decision is not None and decision.status == RESOLUTION_DECISION_ACCEPTED:
        raise InvalidResolutionDecisionError("this entity pair has already been accepted")
    if override is not None:
        for conflict in conflicts:
            record_override(
                session,
                conflict,
                override=override,
                keeper_entity_id=keeper_entity.id,
                duplicate_entity_id=duplicate_entity.id,
                supersede=decision is None or conflict.decision.id != decision.id,
            )

    # Same keyspace rule as record_resolution_decision_pair: new rows follow
    # the governing contract ('*' when wildcard-governed); existing rows keep
    # their keyspace to avoid pair-unique collisions across keyspaces.
    keyspace = (
        decision.entity_type_name
        if decision is not None
        else helpers.governing_decision_keyspace(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            entity_type_name=keeper_entity.entity_type,
        )
    )
    evidence_value = note or f"{duplicate_entity.canonical_name} -> {keeper_entity.canonical_name}"
    values: dict[str, Any] = {
        "tenant_id": tenant_id,
        "project_id": project_id,
        "entity_type_name": keyspace,
        "pair_key": pair_key,
        "source_entity_id": duplicate_entity.id,
        "candidate_entity_id": keeper_entity.id,
        "source_entity_snapshot": helpers.entity_snapshot(duplicate_entity),
        "candidate_entity_snapshot": helpers.entity_snapshot(keeper_entity),
        "source_kind": "manual_merge",
        "evidence_label": "operator",
        "evidence_value": str(evidence_value)[:2048],
        "proposed_by_run_id": None,
        "proposed_by_run_node_id": None,
    }
    if decision is None:
        decision = EntityResolutionDecision(**values)
    else:
        for key, value in values.items():
            setattr(decision, key, value)
        decision.status = RESOLUTION_DECISION_PROPOSED
        decision.protected = False
        decision.winner_entity_id = None
        decision.retired_entity_id = None
        decision.decided_by = None
        decision.decided_at = None
        decision.decision_note = None
        decision.resolved_outcome = None
        decision.resolution_disposition = None
    session.add(decision)
    session.flush()
    return decision


__all__ = [
    "resolution_pair_key",
    "record_resolution_decision_pair",
    "record_manual_merge_decision",
]
