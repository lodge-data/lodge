"""Directional specialization replacements for corrected identity merges."""

from __future__ import annotations

import uuid

from sqlmodel import Session

from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_PROPOSED,
    RESOLUTION_DECISION_REJECTED,
    EntityResolutionDecision,
)
from backend.modules.ontology.active_revision_access import active_entity_graph_revision
from backend.modules.ontology.cross_project_resolution.decision_guard import (
    is_cross_project_decision,
)
from backend.modules.ontology.identity_resolution.outcomes import (
    SPECIALIZATION_OUTCOMES,
    specialization_endpoints,
)
from backend.modules.ontology.identity_resolution.specialization_relationship_import import (
    RELATIONSHIP_PLAN_SCHEMA,
    import_specialization_relationship_plan_rows,
)
from backend.modules.ontology.read_models.revision import canonical_entity_id_for_member
from backend.modules.ontology.resolution.decision_errors import InvalidResolutionDecisionError
from backend.modules.ontology.specialization import SPECIALIZATION_RELATIONSHIP_TYPE


def validate_repair_outcome(resolved_outcome: str) -> None:
    if resolved_outcome not in {"distinct", *SPECIALIZATION_OUTCOMES}:
        raise InvalidResolutionDecisionError("unsupported repair outcome")


def validate_restore_outcome(resolved_outcome: str) -> None:
    if resolved_outcome not in {"same_entity", *SPECIALIZATION_OUTCOMES}:
        raise InvalidResolutionDecisionError("unsupported restore outcome")


def validate_specializable_decision(decision: EntityResolutionDecision) -> None:
    if is_cross_project_decision(decision):
        raise InvalidResolutionDecisionError(
            "a match between records of two projects is linked, never a specialization edge"
        )
    if decision.status not in {
        RESOLUTION_DECISION_PROPOSED,
        RESOLUTION_DECISION_REJECTED,
    }:
        raise InvalidResolutionDecisionError(
            "only proposed or rejected resolution decisions can become "
            "specialization edges"
        )
    if (
        decision.status == RESOLUTION_DECISION_REJECTED
        and decision.resolved_outcome != "distinct"
    ):
        raise InvalidResolutionDecisionError(
            "only rejected distinct decisions can become specialization edges"
        )


def apply_specialization_corrections(
    session: Session,
    *,
    decisions: list[EntityResolutionDecision],
    resolved_outcomes: dict[uuid.UUID, str],
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    note: str | None,
    batch_id: str,
) -> None:
    active_revision = active_entity_graph_revision(session, project_id=project_id)
    if active_revision is None or active_revision.tenant_id != tenant_id:
        raise InvalidResolutionDecisionError(
            "specialization repair requires an active attributable graph revision"
        )
    rows = []
    for decision in decisions:
        outcome = resolved_outcomes.get(decision.id, "distinct")
        if outcome not in SPECIALIZATION_OUTCOMES:
            continue
        assert decision.source_entity_id is not None
        assert decision.candidate_entity_id is not None
        original_from_entity_id, original_to_entity_id = specialization_endpoints(
            outcome,
            left_id=decision.source_entity_id,
            right_id=decision.candidate_entity_id,
        )
        from_entity_id = canonical_entity_id_for_member(
            session,
            active_revision_id=active_revision.id,
            entity_id=original_from_entity_id,
        )
        to_entity_id = canonical_entity_id_for_member(
            session,
            active_revision_id=active_revision.id,
            entity_id=original_to_entity_id,
        )
        if from_entity_id == to_entity_id:
            raise InvalidResolutionDecisionError(
                "specialization repair endpoints remain in the same identity component"
            )
        rows.append(
            {
                "schema": RELATIONSHIP_PLAN_SCHEMA,
                "package_id": str(decision.id),
                "from_entity_id": str(from_entity_id),
                "to_entity_id": str(to_entity_id),
                "relationship_type": SPECIALIZATION_RELATIONSHIP_TYPE,
                "confidence": 1.0,
                "rationale": note or "Operator corrected an identity merge to specialization.",
                "evidence_summary": (
                    note or "Operator corrected an identity merge to specialization."
                ),
                "properties": {
                    "operator_correction": {
                        "decision_id": str(decision.id),
                        "resolved_outcome": outcome,
                        "original_from_entity_id": str(original_from_entity_id),
                        "original_to_entity_id": str(original_to_entity_id),
                    }
                },
            }
        )
    if not rows:
        return
    result = import_specialization_relationship_plan_rows(
        session,
        rows=rows,
        project_id=project_id,
        tenant_id=tenant_id,
        actor_id=actor_id,
        apply=True,
        accept=True,
        batch_id=batch_id,
    )
    if result.errors or result.stats["accepted"] != len(rows):
        raise InvalidResolutionDecisionError(
            f"specialization repair replacement failed: {result.to_json()}"
        )


__all__ = [
    "apply_specialization_corrections",
    "validate_repair_outcome",
    "validate_restore_outcome",
    "validate_specializable_decision",
]
