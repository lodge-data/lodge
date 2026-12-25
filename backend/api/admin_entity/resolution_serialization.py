"""Admin API for reviewed contract-backed entity-resolution decisions."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any, Optional

from pydantic import BaseModel, Field
from sqlmodel import Session, col, select

from backend.api.response_docs import OpenResponse
from backend.models.knowledge.entity_resolution_decisions import (
    EntityMergeHistory,
    EntityResolutionDecision,
)
from backend.models.knowledge.identity_resolution import EntityResolutionCandidate
from backend.models.knowledge.identity_resolution_constants import CROSS_PROJECT_LINK_SOURCE_KIND
from backend.modules.ontology.identity_resolution.model_result_origin import public_result_metadata

#: The human cannot-link decisions a manual merge's person explicitly overrides.
OverrideCannotLinkDecisionIds = Annotated[
    list[uuid.UUID],
    Field(
        default_factory=list,
        max_length=100,
        description=(
            "Human cannot-link decisions the signed-in person explicitly overrides. "
            "A merge that crosses one not named here returns 409 naming it."
        ),
    ),
]


class EntityResolutionDecisionRead(BaseModel):
    id: uuid.UUID
    tenant_id: Optional[uuid.UUID]
    project_id: uuid.UUID
    entity_type_name: str
    pair_key: str
    source_entity_id: Optional[uuid.UUID]
    candidate_entity_id: Optional[uuid.UUID]
    source_entity_snapshot: dict[str, Any]
    candidate_entity_snapshot: dict[str, Any]
    source_kind: str
    evidence_label: str
    evidence_value: str
    status: str
    protected: bool
    proposed_by_run_id: Optional[uuid.UUID]
    proposed_by_run_node_id: Optional[uuid.UUID]
    winner_entity_id: Optional[uuid.UUID]
    retired_entity_id: Optional[uuid.UUID]
    decided_by: Optional[uuid.UUID]
    # The agent that decided for ``decided_by`` ("MCP: Claude"); None when that
    # person decided in their own session.
    decided_via: Optional[str] = None
    decided_at: Optional[datetime]
    decision_note: Optional[str]
    predicted_outcome: Optional[str]
    predicted_confidence: Optional[float]
    prediction_metadata: dict[str, Any]
    resolved_outcome: Optional[str]
    resolution_disposition: Optional[str]
    reversible: bool = False
    candidate_id: Optional[uuid.UUID] = None
    candidate_source_kind: Optional[str] = None
    contract_id: Optional[uuid.UUID] = None
    contract_version: Optional[int] = None
    score: Optional[float] = None
    action: Optional[str] = None
    explanation: Optional[str] = None
    evidence: Optional[dict[str, Any]] = None
    created_at: datetime
    updated_at: datetime


class EntityMergeHistoryRead(BaseModel):
    id: uuid.UUID
    tenant_id: Optional[uuid.UUID]
    project_id: uuid.UUID
    decision_id: uuid.UUID
    entity_type_name: str
    keeper_entity_id: uuid.UUID
    retired_entity_id: uuid.UUID
    keeper_entity_snapshot_before: dict[str, Any]
    retired_entity_snapshot_before: dict[str, Any]
    keeper_entity_snapshot_after: dict[str, Any]
    relationship_rebase_summary: dict[str, Any]
    profile_rebase_summary: dict[str, Any]
    merged_by: Optional[uuid.UUID]
    merged_at: datetime
    created_at: datetime
    updated_at: datetime


class DecisionAcceptBody(BaseModel):
    keeper_entity_id: uuid.UUID
    note: Optional[str] = Field(default=None, max_length=2000)
    canonical_name: Optional[str] = Field(default=None, max_length=512)


class DecisionRejectBody(BaseModel):
    """A person's cannot-link. Always protected: only another person's explicit
    decision changes it."""

    note: Optional[str] = Field(default=None, max_length=2000)


class DecisionSpecializationBody(BaseModel):
    from_entity_id: uuid.UUID
    to_entity_id: uuid.UUID
    note: Optional[str] = Field(default=None, max_length=2000)


class ManualMergeBody(BaseModel):
    project_id: uuid.UUID
    keeper_entity_id: uuid.UUID
    duplicate_entity_id: uuid.UUID
    note: Optional[str] = Field(default=None, max_length=2000)
    override_cannot_link_decision_ids: OverrideCannotLinkDecisionIds


class DecisionAcceptRead(BaseModel):
    decision: EntityResolutionDecisionRead
    merge_history: EntityMergeHistoryRead
    keeper_entity_id: uuid.UUID
    retired_entity_id: uuid.UUID


class DecisionSpecializationRead(BaseModel):
    decision: EntityResolutionDecisionRead
    relationship_proposal_id: uuid.UUID
    from_entity_id: uuid.UUID
    to_entity_id: uuid.UUID
    relationship_type: str


class ResolutionDecisionStats(OpenResponse):
    by_status: dict[str, int] = Field(description="Decision counts keyed by status.")
    proposed_by_type: dict[str, int] = Field(description="Open proposals keyed by entity type.")
    active_runs_by_type: dict[str, str] = Field(
        description=(
            "Most advanced unfinished run status (running, cancelling, queued, pending) "
            "keyed by entity type. Types with no unfinished run are absent."
        )
    )


def _candidates_by_decision(
    session: Session,
    decisions: list[EntityResolutionDecision],
) -> dict[uuid.UUID, EntityResolutionCandidate]:
    decision_ids = [row.id for row in decisions]
    if not decision_ids:
        return {}
    rows = session.exec(
        select(EntityResolutionCandidate).where(
            col(EntityResolutionCandidate.decision_id).in_(decision_ids)
        )
    ).all()
    return {row.decision_id: row for row in rows if row.decision_id is not None}


def _physical_merge_decision_ids(
    session: Session,
    decisions: list[EntityResolutionDecision],
) -> set[uuid.UUID]:
    decision_ids = [row.id for row in decisions]
    if not decision_ids:
        return set()
    return {
        decision_id
        for decision_id in session.exec(
            select(EntityMergeHistory.decision_id).where(
                col(EntityMergeHistory.decision_id).in_(decision_ids)
            )
        ).all()
        if decision_id is not None
    }


def _decision_to_read(
    row: EntityResolutionDecision,
    candidate: EntityResolutionCandidate | None = None,
    *,
    reversible: bool = False,
    live_snapshots: dict | None = None,
) -> EntityResolutionDecisionRead:
    cross_project = row.source_kind == CROSS_PROJECT_LINK_SOURCE_KIND
    snapshots = live_snapshots or {}
    return EntityResolutionDecisionRead(
        id=row.id,
        tenant_id=row.tenant_id,
        project_id=row.project_id,
        entity_type_name=row.entity_type_name,
        pair_key=row.pair_key,
        source_entity_id=row.source_entity_id,
        candidate_entity_id=row.candidate_entity_id,
        source_entity_snapshot=(
            snapshots.get(row.source_entity_id, {})
            if cross_project
            else dict(row.source_entity_snapshot or {})
        ),
        candidate_entity_snapshot=(
            snapshots.get(row.candidate_entity_id, {})
            if cross_project
            else dict(row.candidate_entity_snapshot or {})
        ),
        source_kind=row.source_kind,
        evidence_label=row.evidence_label,
        evidence_value=row.evidence_value,
        status=row.status,
        protected=row.protected,
        proposed_by_run_id=row.proposed_by_run_id,
        proposed_by_run_node_id=row.proposed_by_run_node_id,
        winner_entity_id=row.winner_entity_id,
        retired_entity_id=row.retired_entity_id,
        decided_by=row.decided_by,
        decided_via=row.decided_via,
        decided_at=row.decided_at,
        decision_note=row.decision_note,
        predicted_outcome=row.predicted_outcome,
        predicted_confidence=row.predicted_confidence,
        prediction_metadata=public_result_metadata(row.prediction_metadata),
        resolved_outcome=row.resolved_outcome,
        resolution_disposition=row.resolution_disposition,
        reversible=reversible,
        candidate_id=candidate.id if candidate is not None else None,
        candidate_source_kind=candidate.source_kind if candidate is not None else None,
        contract_id=candidate.contract_id if candidate is not None else None,
        contract_version=candidate.contract_version if candidate is not None else None,
        score=candidate.score if candidate is not None else None,
        action=candidate.action if candidate is not None else None,
        explanation=candidate.explanation if candidate is not None and not cross_project else None,
        evidence=dict(candidate.evidence or {}) if candidate is not None else None,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _history_to_read(row: EntityMergeHistory) -> EntityMergeHistoryRead:
    if row.decision_id is None or row.keeper_entity_id is None:
        raise ValueError("merge history row is missing required decision or keeper id")
    return EntityMergeHistoryRead(
        id=row.id,
        tenant_id=row.tenant_id,
        project_id=row.project_id,
        decision_id=row.decision_id,
        entity_type_name=row.entity_type_name,
        keeper_entity_id=row.keeper_entity_id,
        retired_entity_id=row.retired_entity_id,
        keeper_entity_snapshot_before=dict(row.keeper_entity_snapshot_before or {}),
        retired_entity_snapshot_before=dict(row.retired_entity_snapshot_before or {}),
        keeper_entity_snapshot_after=dict(row.keeper_entity_snapshot_after or {}),
        relationship_rebase_summary=public_result_metadata(row.relationship_rebase_summary),
        profile_rebase_summary=dict(row.profile_rebase_summary or {}),
        merged_by=row.merged_by,
        merged_at=row.merged_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )
