from __future__ import annotations

from fastapi.testclient import TestClient
from sqlmodel import Session, col, select

from backend.models.knowledge.entities import Entity, EntityRelationship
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
from backend.modules.ontology.projection.contract import REVIEW_STATUS_ACCEPTED
from backend.modules.ontology.specialization import SPECIALIZATION_RELATIONSHIP_TYPE
from backend.tests.unit.ontology.ontology_resolution_test_helpers import (
    make_entity,
    make_review_candidate,
)


def test_admin_can_dry_run_review_package_action_import(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    left = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="Acme",
        aliases=[],
        properties={},
        mention_count=1,
    )
    right = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="Acme Inc",
        aliases=[],
        properties={},
        mention_count=1,
    )
    db_session.add_all([left, right])
    db_session.flush()
    decision = EntityResolutionDecision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="organization",
        pair_key=":".join(sorted([str(left.id), str(right.id)])),
        source_entity_id=left.id,
        candidate_entity_id=right.id,
        source_entity_snapshot={"canonical_name": left.canonical_name},
        candidate_entity_snapshot={"canonical_name": right.canonical_name},
        source_kind="review_package",
        evidence_label="review_package",
        evidence_value="api test",
        status=RESOLUTION_DECISION_PROPOSED,
    )
    db_session.add(decision)
    db_session.commit()

    response = admin_client.post(
        "/api/admin/entity-resolution-decisions/review-package-actions/import",
        json={
            "project_id": str(project.id),
            "apply": False,
            "batch_id": "api-dry-run",
            "actions": [
                {
                    "package_id": "pkg-1",
                    "decision_id": str(decision.id),
                    "action": "reject_decision",
                    "entity_type": "organization",
                    "note": "not the same org",
                }
            ],
        },
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["verdict"] == "dry_run_pass"
    assert payload["applied"] is False
    assert payload["stats"]["valid"] == 1
    db_session.refresh(decision)
    assert decision.status == RESOLUTION_DECISION_PROPOSED


def test_an_imported_rejection_is_always_protected(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    """Only the internal multi-outcome planner closes a pair without a cannot-link;
    the API's row model drops the planner's flag and the retired ``protected``."""

    left = make_entity(db_session, project, "Nora Blake")
    right = make_entity(db_session, project, "N. Blake")
    decision = EntityResolutionDecision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="person",
        pair_key=":".join(sorted([str(left.id), str(right.id)])),
        source_entity_id=left.id,
        candidate_entity_id=right.id,
        source_kind="review_package",
        evidence_label="review_package",
        evidence_value="api test",
        status=RESOLUTION_DECISION_PROPOSED,
    )
    db_session.add(decision)
    db_session.commit()

    response = admin_client.post(
        "/api/admin/entity-resolution-decisions/review-package-actions/import",
        json={
            "project_id": str(project.id),
            "apply": True,
            "batch_id": "api-unprotect-attempt",
            "actions": [
                {
                    "package_id": "pkg-1",
                    "decision_id": str(decision.id),
                    "action": "reject_decision",
                    "entity_type": "person",
                    "insufficient_context": True,
                    "protected": False,
                }
            ],
        },
    )

    assert response.status_code == 200, response.text
    db_session.refresh(decision)
    assert decision.status == RESOLUTION_DECISION_REJECTED
    assert decision.protected is True


def test_admin_can_plan_review_package_actions_from_model_evidence(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    left = make_entity(db_session, project, "Acme", entity_type="organization")
    right = make_entity(db_session, project, "Acme Inc", entity_type="organization")
    candidate = make_review_candidate(
        db_session,
        project,
        left,
        right,
        adjudication={
            "state": "complete",
            "verdict": "distinct",
            "confidence": 0.999,
            "rationale": "different organizations",
        },
    )
    db_session.commit()

    response = admin_client.post(
        "/api/admin/entity-resolution-decisions/review-package-actions/plan",
        json={
            "project_id": str(project.id),
            "package_id": "api-plan",
            "limit": 10,
            "min_distinct_confidence": 0.995,
        },
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["verdict"] == "ready"
    assert payload["stats"]["planned"] == 1
    assert payload["actions"] == [
        {
            "package_id": "api-plan",
            "decision_id": str(candidate.decision_id),
            "action": "reject_decision",
            "entity_type": "organization",
            "keeper_entity_id": None,
            "confidence": 0.999,
            "rationale": "different organizations",
            "note": "planned from Lodge model adjudication evidence",
        }
    ]


def test_admin_can_mark_resolution_pair_as_specialization(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    db_session.add_all(
        [
            EntityTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="actor",
                display_name="Actor",
            ),
            EntityTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="university",
                display_name="University",
                parent_type="actor",
            ),
            EntityTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="collective",
                display_name="Collective",
            ),
            EntityTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="sports_team",
                display_name="Sports Team",
                parent_type="collective",
            ),
        ]
    )
    university = make_entity(
        db_session,
        project,
        "University of Michigan",
        entity_type="university",
    )
    football = make_entity(
        db_session,
        project,
        "Michigan football",
        entity_type="sports_team",
    )
    decision = EntityResolutionDecision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="sports_team",
        pair_key=":".join(sorted([str(football.id), str(university.id)])),
        source_entity_id=football.id,
        candidate_entity_id=university.id,
        source_entity_snapshot={"canonical_name": football.canonical_name},
        candidate_entity_snapshot={"canonical_name": university.canonical_name},
        source_kind="manual_review_test",
        evidence_label="name_context",
        evidence_value="same school context, not same entity",
        status=RESOLUTION_DECISION_PROPOSED,
    )
    db_session.add(decision)
    db_session.commit()

    response = admin_client.post(
        f"/api/admin/entity-resolution-decisions/{decision.id}/specialize",
        json={
            "from_entity_id": str(football.id),
            "to_entity_id": str(university.id),
            "note": "football is an athletics facet of the university",
        },
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["relationship_type"] == SPECIALIZATION_RELATIONSHIP_TYPE
    assert payload["from_entity_id"] == str(football.id)
    assert payload["to_entity_id"] == str(university.id)
    db_session.refresh(decision)
    assert decision.status == RESOLUTION_DECISION_REJECTED
    assert decision.protected is True
    relationship = db_session.exec(
        select(EntityRelationship)
        .where(col(EntityRelationship.from_entity_id) == football.id)
        .where(col(EntityRelationship.to_entity_id) == university.id)
        .where(col(EntityRelationship.relationship_type) == SPECIALIZATION_RELATIONSHIP_TYPE)
    ).one()
    assert relationship.review_status == REVIEW_STATUS_ACCEPTED
    proposal = db_session.get(
        OntologyGraphFactProposal,
        payload["relationship_proposal_id"],
    )
    assert proposal is not None
    assert proposal.status == REVIEW_STATUS_ACCEPTED


def test_admin_can_correct_rejected_distinct_pair_to_specialization(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    db_session.add_all(
        [
            EntityTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="actor",
                display_name="Actor",
            ),
            EntityTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="organization",
                display_name="Organization",
                parent_type="actor",
            ),
            EntityTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="place",
                display_name="Place",
            ),
            EntityTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="facility",
                display_name="Facility",
                parent_type="place",
            ),
            EntityTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="food_facility",
                display_name="Food Facility",
                parent_type="facility",
            ),
        ]
    )
    company = make_entity(db_session, project, "Acme Foods", entity_type="organization")
    facility = make_entity(
        db_session,
        project,
        "Acme Foods - Madison",
        entity_type="food_facility",
    )
    decision = EntityResolutionDecision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="*",
        pair_key=":".join(sorted([str(company.id), str(facility.id)])),
        source_entity_id=facility.id,
        candidate_entity_id=company.id,
        source_entity_snapshot={
            "id": str(facility.id),
            "entity_type": facility.entity_type,
            "canonical_name": facility.canonical_name,
        },
        candidate_entity_snapshot={
            "id": str(company.id),
            "entity_type": company.entity_type,
            "canonical_name": company.canonical_name,
        },
        source_kind="learned_auto",
        evidence_label="distinct",
        evidence_value="0.62",
        status=RESOLUTION_DECISION_REJECTED,
        protected=False,
        predicted_outcome="distinct",
        predicted_confidence=0.62,
        resolved_outcome="distinct",
        resolution_disposition="auto_applied",
    )
    db_session.add(decision)
    db_session.commit()

    response = admin_client.post(
        f"/api/admin/entity-resolution-decisions/{decision.id}/specialize",
        json={
            "from_entity_id": str(facility.id),
            "to_entity_id": str(company.id),
            "note": "The facility is a site facet of the company.",
        },
    )

    assert response.status_code == 200, response.text
    db_session.refresh(decision)
    assert decision.status == RESOLUTION_DECISION_REJECTED
    assert decision.protected is True
    assert decision.resolved_outcome == "specialization_left_to_right"
    assert decision.resolution_disposition == "corrected"


def test_admin_can_plan_review_package_actions_from_categorical_evidence(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    """Post-cutover runs stamp outcome/confidence at the evidence top level."""

    merge_left = make_entity(db_session, project, "Summit CU", entity_type="organization")
    merge_right = make_entity(
        db_session, project, "Summit Credit Union", entity_type="organization"
    )
    merge_candidate = make_review_candidate(
        db_session,
        project,
        merge_left,
        merge_right,
        evidence={
            "outcome": "same_entity",
            "confidence": 0.998,
            "rationale": "same charter and address",
            "scoring_backend": "learned_cross_encoder",
        },
    )
    unsure_left = make_entity(db_session, project, "Lakeview CU", entity_type="organization")
    unsure_right = make_entity(db_session, project, "Lakeside CU", entity_type="organization")
    make_review_candidate(
        db_session,
        project,
        unsure_left,
        unsure_right,
        evidence={
            "outcome": "insufficient_context",
            "confidence": 0.41,
            "rationale": "not enough shared evidence",
        },
    )
    db_session.commit()

    response = admin_client.post(
        "/api/admin/entity-resolution-decisions/review-package-actions/plan",
        json={
            "project_id": str(project.id),
            "package_id": "api-plan-categorical",
            "limit": 10,
            "min_merge_confidence": 0.99,
        },
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["stats"]["planned"] == 1
    assert payload["stats"]["skipped_unsure"] == 1
    assert payload["stats"]["skipped_missing_verdict"] == 0
    (action,) = payload["actions"]
    assert action["decision_id"] == str(merge_candidate.decision_id)
    assert action["action"] == "accept_decision"
    assert action["confidence"] == 0.998
    assert action["keeper_entity_id"] in {str(merge_left.id), str(merge_right.id)}
