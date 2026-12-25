from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlmodel import Session, col, select

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_PROPOSED,
    RESOLUTION_DECISION_REJECTED,
    EntityResolutionDecision,
)
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.ontology_graph_fact_proposals import (
    OntologyGraphFactProposal,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.multi_outcome_import import (
    import_multi_outcome_adjudication,
    plan_multi_outcome_identity_actions,
)
from backend.modules.ontology.specialization import SPECIALIZATION_RELATIONSHIP_TYPE

pytestmark = [pytest.mark.unit, pytest.mark.usefixtures("acting_admin")]


def test_specialization_import_rejects_identity_and_proposes_graph_fact(
    db_session: Session,
    project: Project,
) -> None:
    db_session.add_all([_type(project, "university"), _type(project, "sports_team")])
    parent = _entity(db_session, project, "university", "University of Michigan")
    child = _entity(db_session, project, "sports_team", "Michigan football")
    decision = _decision(db_session, project, child, parent, entity_type="sports_team")
    accepted_row = {
        "decision_id": "row-specialization",
        "pair_key": decision.pair_key,
        "entity_type": "sports_team",
        "left_entity_id": str(child.id),
        "right_entity_id": str(parent.id),
        "outcome": "specialization_of",
        "confidence": "high",
        "specialization_direction": "left_to_right",
        "rationale": "Michigan football is an athletics facet of the university",
        "policy_version": "test-policy",
    }
    relationship_row = {
        "schema": "lodge.training.review_package_relationship_plan.v1",
        "package_id": "row-specialization",
        "from_entity_id": str(child.id),
        "to_entity_id": str(parent.id),
        "relationship_type": SPECIALIZATION_RELATIONSHIP_TYPE,
        "confidence": 0.95,
        "rationale": "directional university/program evidence",
        "properties": {"m3_adjudication": {"decision_id": "row-specialization"}},
    }

    result = import_multi_outcome_adjudication(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        accepted_rows=[accepted_row],
        relationship_rows=[relationship_row],
        apply_identity=True,
        apply_relationships=True,
        batch_id="batch-specialization",
    )

    assert result.verdict == "applied"
    assert result.identity_plan.stats["reject_decision"] == 1
    assert result.relationship_import is not None
    assert result.relationship_import.stats["created"] == 1
    db_session.refresh(decision)
    assert decision.status == RESOLUTION_DECISION_REJECTED
    assert decision.protected is True
    proposal = db_session.exec(
        select(OntologyGraphFactProposal)
        .where(col(OntologyGraphFactProposal.from_entity_id) == child.id)
        .where(col(OntologyGraphFactProposal.to_entity_id) == parent.id)
        .where(col(OntologyGraphFactProposal.relationship_type) == SPECIALIZATION_RELATIONSHIP_TYPE)
    ).one()
    assert (
        proposal.proposed_payload["properties"]["m3_adjudication"]["identity_outcome"]
        == "protected_distinct"
    )


def test_accepted_specialization_touches_endpoint_entities(
    db_session: Session,
    project: Project,
) -> None:
    db_session.add_all([_type(project, "university"), _type(project, "sports_team")])
    parent = _entity(db_session, project, "university", "University of Michigan")
    child = _entity(db_session, project, "sports_team", "Michigan football")
    original_timestamp = datetime(2020, 1, 1, tzinfo=timezone.utc)
    parent.updated_at = original_timestamp
    child.updated_at = original_timestamp
    db_session.add(parent)
    db_session.add(child)
    db_session.flush()

    result = import_multi_outcome_adjudication(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        relationship_rows=[
            {
                "schema": "lodge.training.review_package_relationship_plan.v1",
                "package_id": "row-specialization",
                "from_entity_id": str(child.id),
                "to_entity_id": str(parent.id),
                "relationship_type": SPECIALIZATION_RELATIONSHIP_TYPE,
                "confidence": 0.95,
                "rationale": "directional university/program evidence",
                "properties": {"m3_adjudication": {"decision_id": "row-specialization"}},
            }
        ],
        apply_relationships=True,
        accept_relationships=True,
        batch_id="batch-specialization-touch",
    )

    assert result.verdict == "applied", result.to_json()
    assert result.relationship_import is not None
    assert result.relationship_import.stats["accepted"] == 1
    db_session.refresh(parent)
    db_session.refresh(child)
    assert parent.updated_at > original_timestamp
    assert child.updated_at > original_timestamp


def test_packet_distinct_rejects_concrete_pair_rows(
    db_session: Session,
    project: Project,
) -> None:
    left = _entity(db_session, project, "university", "Florida")
    right = _entity(db_session, project, "university", "Florida State")
    decision = _decision(db_session, project, left, right, entity_type="university")

    result = import_multi_outcome_adjudication(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        packet_decision_rows=[
            {
                "packet_id": "packet-1",
                "decision_id": "packet-decision-1",
                "outcome": "distinct",
                "confidence": "high",
                "rationale": "different universities",
            }
        ],
        packet_pair_rows=[
            {
                "component_packet_id": "packet-1",
                "pair_key": decision.pair_key,
                "entity_type": "university",
                "left_entity_id": str(left.id),
                "right_entity_id": str(right.id),
            }
        ],
        apply_identity=True,
        batch_id="batch-packet-distinct",
    )

    assert result.verdict == "applied"
    assert result.identity_plan.stats["reject_decision"] == 1
    db_session.refresh(decision)
    assert decision.status == RESOLUTION_DECISION_REJECTED
    assert decision.protected is True


def test_insufficient_context_finalizes_without_protected_cannot_link(
    db_session: Session,
    project: Project,
) -> None:
    left = _entity(db_session, project, "university", "Miami")
    right = _entity(db_session, project, "university", "Miami University")
    decision = _decision(db_session, project, left, right, entity_type="university")

    result = import_multi_outcome_adjudication(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        accepted_rows=[
            {
                "decision_id": "sparse-miami",
                "pair_key": decision.pair_key,
                "entity_type": "university",
                "left_entity_id": str(left.id),
                "right_entity_id": str(right.id),
                "outcome": "insufficient_context",
                "confidence": 0.99,
                "rationale": "the mentions are too sparse to resolve safely",
            }
        ],
        apply_identity=True,
        batch_id="batch-insufficient-context",
    )

    assert result.verdict == "applied"
    assert result.identity_plan.stats["finalized_insufficient_context"] == 1
    assert result.identity_plan.stats["reject_decision"] == 1
    db_session.refresh(decision)
    assert decision.status == RESOLUTION_DECISION_REJECTED
    assert decision.protected is False
    assert "finalized without protected cannot-link" in (decision.decision_note or "")


def test_packet_same_entity_is_deferred_until_merge_plan_exists(
    db_session: Session,
    project: Project,
) -> None:
    left = _entity(db_session, project, "university", "Notre Dame")
    right = _entity(db_session, project, "university", "University of Notre Dame")
    decision = _decision(db_session, project, left, right, entity_type="university")

    result = import_multi_outcome_adjudication(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        packet_decision_rows=[
            {
                "packet_id": "packet-1",
                "decision_id": "packet-decision-1",
                "outcome": "same_entity",
                "confidence": "high",
                "rationale": "component aliases match",
            }
        ],
        packet_pair_rows=[
            {
                "component_packet_id": "packet-1",
                "pair_key": decision.pair_key,
                "entity_type": "university",
                "left_entity_id": str(left.id),
                "right_entity_id": str(right.id),
            }
        ],
        apply_identity=True,
        batch_id="batch-packet-same",
    )

    assert result.verdict == "dry_run_pass"
    assert result.identity_plan.actions == []
    assert result.identity_plan.stats["deferred_packet_same_entity"] == 1
    db_session.refresh(decision)
    assert decision.status == RESOLUTION_DECISION_PROPOSED


def test_multi_outcome_apply_refuses_a_batch_whose_merges_retire_each_others_records(
    db_session: Session,
    project: Project,
) -> None:
    first = _entity(db_session, project, "organization", "Acme")
    middle = _entity(db_session, project, "organization", "Acme Inc")
    third = _entity(db_session, project, "organization", "Acme Labs")
    first_decision = _decision(db_session, project, first, middle)
    second_decision = _decision(db_session, project, middle, third)

    result = import_multi_outcome_adjudication(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        accepted_rows=[
            {
                "decision_id": "same-1",
                "pair_key": first_decision.pair_key,
                "entity_type": "organization",
                "left_entity_id": str(first.id),
                "right_entity_id": str(middle.id),
                "keeper_entity_id": str(first.id),
                "outcome": "same_entity",
            },
            {
                "decision_id": "same-2",
                "pair_key": second_decision.pair_key,
                "entity_type": "organization",
                "left_entity_id": str(middle.id),
                "right_entity_id": str(third.id),
                "keeper_entity_id": str(middle.id),
                "outcome": "same_entity",
            },
        ],
        apply_identity=True,
        batch_id="batch-stale-merge",
    )

    # The first merge retires the record the second one names, so nothing is written.
    assert result.verdict == "fail"
    assert result.identity_import is not None
    assert result.identity_import.stats["applied"] == 0
    (conflict,) = result.identity_import.errors
    assert str(second_decision.id) in conflict["error"]
    assert str(first_decision.id) in conflict["error"]
    db_session.refresh(first_decision)
    db_session.refresh(second_decision)
    assert first_decision.status == RESOLUTION_DECISION_PROPOSED
    assert second_decision.status == RESOLUTION_DECISION_PROPOSED


def test_multi_outcome_plan_skips_merge_rows_with_already_stale_endpoints(
    db_session: Session,
    project: Project,
) -> None:
    left = _entity(db_session, project, "sports_team", "Miami (OH) RedHawks")
    right = _entity(db_session, project, "sports_team", "Miami RedHawks")
    decision = _decision(db_session, project, left, right, entity_type="sports_team")
    decision.source_entity_id = None
    decision.candidate_entity_id = None
    db_session.add(decision)
    db_session.flush()

    result = import_multi_outcome_adjudication(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        accepted_rows=[
            {
                "decision_id": "same-stale",
                "pair_key": decision.pair_key,
                "entity_type": "sports_team",
                "left_entity_id": str(left.id),
                "right_entity_id": str(right.id),
                "outcome": "same_entity",
            }
        ],
        apply_identity=True,
        batch_id="batch-already-stale-merge",
    )

    assert result.verdict == "dry_run_pass"
    assert result.identity_plan.errors == []
    assert result.identity_plan.actions == []
    assert result.identity_plan.stats["skipped_stale_live_endpoint"] == 1


def test_conflicting_multi_outcome_actions_fail_closed(
    db_session: Session,
    project: Project,
) -> None:
    left = _entity(db_session, project, "organization", "Acme")
    right = _entity(db_session, project, "organization", "Acme Labs")
    decision = _decision(db_session, project, left, right)

    result = plan_multi_outcome_identity_actions(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        accepted_rows=[
            {
                "decision_id": "same",
                "pair_key": decision.pair_key,
                "entity_type": "organization",
                "left_entity_id": str(left.id),
                "right_entity_id": str(right.id),
                "outcome": "same_entity",
            },
            {
                "decision_id": "distinct",
                "pair_key": decision.pair_key,
                "entity_type": "organization",
                "left_entity_id": str(left.id),
                "right_entity_id": str(right.id),
                "outcome": "distinct",
            },
        ],
        packet_decision_rows=[],
        packet_pair_rows=[],
    )

    assert result.errors
    assert "conflicting multi-outcome actions" in result.errors[0]["error"]


def _entity(
    session: Session,
    project: Project,
    entity_type: str,
    canonical_name: str,
) -> Entity:
    entity = Entity(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type=entity_type,
        canonical_name=canonical_name,
        aliases=[canonical_name],
        properties={},
        mention_count=1,
        source_documents=[],
        context_summary=canonical_name,
    )
    session.add(entity)
    session.flush()
    return entity


def _type(project: Project, name: str) -> EntityTypeDefinition:
    return EntityTypeDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=name,
        display_name=name.replace("_", " ").title(),
        stratum="world",
    )


def _decision(
    session: Session,
    project: Project,
    left: Entity,
    right: Entity,
    *,
    entity_type: str = "organization",
) -> EntityResolutionDecision:
    decision = EntityResolutionDecision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=entity_type,
        pair_key=":".join(sorted([str(left.id), str(right.id)])),
        source_entity_id=left.id,
        candidate_entity_id=right.id,
        source_entity_snapshot={"id": str(left.id), "canonical_name": left.canonical_name},
        candidate_entity_snapshot={"id": str(right.id), "canonical_name": right.canonical_name},
        source_kind="m3_multi_outcome_test",
        evidence_label="test",
        evidence_value="test",
        status=RESOLUTION_DECISION_PROPOSED,
    )
    session.add(decision)
    session.flush()
    return decision
