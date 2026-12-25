"""Shared resolution-run helpers for ontology stress fixture tests."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlmodel import Session, col, select

import backend.modules.ontology.identity_resolution as ir
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_PROPOSED,
    EntityResolutionDecision,
)
from backend.models.knowledge.identity_resolution import (
    EntityResolutionCandidate,
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.adjudication import ADJUDICATION_KEY
from backend.modules.ontology.identity_resolution.common import _entity_snapshot


def make_entity(
    session: Session,
    project: Project,
    name: str,
    *,
    entity_type: str = "person",
    aliases: list[str] | None = None,
    mentions: int = 1,
    documents: int = 0,
    created_at: datetime | None = None,
    id: uuid.UUID | None = None,
    **properties: Any,
) -> Entity:
    """Create and flush a minimal entity for resolution fixtures.

    ``mentions``, ``documents`` (a count of source documents), ``created_at``
    and ``id`` set the fields survivor ranking reads.
    """

    entity = Entity(
        **({} if id is None else {"id": id}),
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type=entity_type,
        canonical_name=name,
        aliases=list(aliases or []),
        properties=dict(properties),
        mention_count=mentions,
        source_documents=[f"doc-{index}" for index in range(documents)],
    )
    if created_at is not None:
        entity.created_at = created_at
    session.add(entity)
    session.flush()
    return entity


def make_review_candidate(
    session: Session,
    project: Project,
    source: Entity,
    other: Entity,
    *,
    evidence: dict[str, Any] | None = None,
    adjudication: dict[str, Any] | None = None,
    decision_status: str = RESOLUTION_DECISION_PROPOSED,
) -> EntityResolutionCandidate:
    """Wire a review candidate to a decision the way a real run does.

    Reuses the one contract per (project, entity_type) so repeated calls don't
    collide on the contract-version unique constraint, stores point-in-time
    snapshots on the decision, and optionally stamps an ``adjudication`` record
    into the candidate evidence.
    """

    entity_type = source.entity_type
    contract = session.exec(
        select(EntityResolutionContract)
        .where(col(EntityResolutionContract.project_id) == project.id)
        .where(col(EntityResolutionContract.entity_type_name) == entity_type)
    ).first()
    if contract is None:
        contract = EntityResolutionContract(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name=entity_type,
        )
        session.add(contract)
        session.flush()
    run = EntityResolutionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name=entity_type,
    )
    session.add(run)
    session.flush()
    pair_key = f"{min(str(source.id), str(other.id))}:{max(str(source.id), str(other.id))}"
    decision = EntityResolutionDecision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=entity_type,
        pair_key=pair_key,
        source_entity_id=source.id,
        candidate_entity_id=other.id,
        source_entity_snapshot=_entity_snapshot(source),
        candidate_entity_snapshot=_entity_snapshot(other),
        source_kind="probabilistic",
        evidence_label="name_similarity",
        evidence_value="0.62",
        status=decision_status,
        resolution_run_id=run.id,
    )
    session.add(decision)
    session.flush()
    candidate_evidence = dict(evidence) if evidence is not None else {"name_similarity": "0.62"}
    if adjudication is not None:
        candidate_evidence[ADJUDICATION_KEY] = adjudication
    candidate = EntityResolutionCandidate(
        tenant_id=project.tenant_id,
        project_id=project.id,
        run_id=run.id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name=entity_type,
        pair_key=pair_key,
        source_entity_id=source.id,
        candidate_entity_id=other.id,
        source_kind="probabilistic",
        score=0.7,
        action="review",
        decision_id=decision.id,
        evidence=candidate_evidence,
    )
    session.add(candidate)
    session.flush()
    return candidate


def run_and_activate_resolution(
    session: Session,
    project: Project,
    entity_type: str,
) -> dict[str, object]:
    contract = session.exec(
        select(EntityResolutionContract)
        .where(col(EntityResolutionContract.project_id) == project.id)
        .where(col(EntityResolutionContract.entity_type_name) == entity_type)
        .where(col(EntityResolutionContract.enabled).is_(True))
    ).one()
    result = ir.run_contract_resolution(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        apply_auto_merge=True,
    )
    if result.graph_revision is not None:
        ir.activate_entity_graph_revision(
            session,
            revision_id=result.graph_revision.id,
            tenant_id=project.tenant_id,
        )
    return {
        "auto_merge": int(result.run.counts.get("auto_merge") or 0),
        "cannot_link": int(result.run.counts.get("cannot_link") or 0),
        "activation_gate_status": str(result.run.counts.get("activation_gate_status") or ""),
        "activation_gate_blocked": bool(result.run.counts.get("activation_gate_blocked")),
    }
