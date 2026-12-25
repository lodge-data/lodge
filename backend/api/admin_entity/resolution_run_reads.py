"""Read models and converters for admin entity-resolution runs."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel, Field

from backend.models.knowledge.identity_resolution import (
    EntityResolutionCandidate,
    EntityResolutionRun,
)
from backend.models.knowledge.identity_resolution_constants import CROSS_PROJECT_LINK_SOURCE_KIND
from backend.modules.ontology.identity_resolution.runs.run_warnings import (
    resolution_run_warnings,
)


class EntityResolutionRunRead(BaseModel):
    id: uuid.UUID
    tenant_id: Optional[uuid.UUID]
    project_id: uuid.UUID
    contract_id: uuid.UUID
    contract_version: int
    entity_type_name: str
    status: str
    execution_state: str
    engine: str
    counts: dict[str, Any]
    progress: dict[str, Any]
    error_text: Optional[str]
    metadata_json: dict[str, Any]
    warnings: list[str] = Field(
        default_factory=list,
        description=(
            "Conditions that limit what this run could find: a blocked activation gate "
            "(no merges applied), entities the embedding frontier never compared, and "
            "composite keys that match only within one source while the entity type "
            "spans several."
        ),
    )
    created_by: Optional[uuid.UUID]
    started_at: Optional[datetime]
    completed_at: Optional[datetime]
    created_at: datetime
    updated_at: datetime


class EntityResolutionCandidateRead(BaseModel):
    id: uuid.UUID
    tenant_id: Optional[uuid.UUID]
    project_id: uuid.UUID
    run_id: uuid.UUID
    contract_id: uuid.UUID
    contract_version: int
    entity_type_name: str
    pair_key: str
    source_entity_id: Optional[uuid.UUID]
    candidate_entity_id: Optional[uuid.UUID]
    source_kind: str
    score: float
    action: str
    explanation: str
    evidence: dict[str, Any]
    decision_id: Optional[uuid.UUID]
    created_at: datetime
    updated_at: datetime


class EntityResolutionClusterRead(BaseModel):
    cluster_key: str
    canonical_entity_id: uuid.UUID
    member_entity_ids: list[uuid.UUID]
    action_counts: dict[str, int]
    min_score: float
    max_score: float


def run_to_read(
    row: EntityResolutionRun, *, operational_only: bool = False
) -> EntityResolutionRunRead:
    from backend.modules.ontology.identity_resolution.candidates.model_asset_encoder import (
        MODEL_REQUESTER_KEY,
    )

    progress = dict(row.progress or {})
    detail = dict(progress.get("detail") or {})
    payload = EntityResolutionRunRead(
        id=row.id,
        tenant_id=row.tenant_id,
        project_id=row.project_id,
        contract_id=row.contract_id,
        contract_version=row.contract_version,
        entity_type_name=row.entity_type_name,
        status=row.status,
        execution_state=str(detail.get("execution_state") or row.status),
        engine=row.engine,
        counts=dict(row.counts or {}),
        progress=progress,
        error_text=row.error_text,
        metadata_json={
            key: value
            for key, value in (row.metadata_json or {}).items()
            if key != MODEL_REQUESTER_KEY
        },
        warnings=resolution_run_warnings(row),
        created_by=row.created_by,
        started_at=row.started_at,
        completed_at=row.completed_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )
    if operational_only:
        from backend.modules.ontology.identity_resolution.runs.operational_reads import (
            operational_run_fields,
        )

        return payload.model_copy(
            update={
                key: value
                for key, value in operational_run_fields(row).items()
                if key in EntityResolutionRunRead.model_fields
            }
        )
    return payload


def candidate_to_read(row: EntityResolutionCandidate) -> EntityResolutionCandidateRead:
    return EntityResolutionCandidateRead(
        id=row.id,
        tenant_id=row.tenant_id,
        project_id=row.project_id,
        run_id=row.run_id,
        contract_id=row.contract_id,
        contract_version=row.contract_version,
        entity_type_name=row.entity_type_name,
        pair_key=row.pair_key,
        source_entity_id=row.source_entity_id,
        candidate_entity_id=row.candidate_entity_id,
        source_kind=row.source_kind,
        score=row.score,
        action=row.action,
        explanation="Review the two source records for the current evidence."
        if row.source_kind == CROSS_PROJECT_LINK_SOURCE_KIND
        else row.explanation,
        evidence=dict(row.evidence or {}),
        decision_id=row.decision_id,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )
