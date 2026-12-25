from __future__ import annotations

import pytest
from sqlmodel import Session

from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_CANDIDATE_AUTO_MERGE,
    RESOLUTION_CANDIDATE_REVIEW,
    EntityResolutionCandidate,
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.models.knowledge.relationship_type_definitions import (
    CARDINALITY_MANY_TO_MANY,
    RelationshipTypeDefinition,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.candidates.component_validation import (
    RELATIONSHIP_ENDPOINT_TYPE_BLOCK_REASON,
    hold_relationship_collapsing_auto_merges,
)
from backend.modules.ontology.identity_resolution.revisions.revisions import (
    ensure_baseline_entity_graph_revision,
)

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("organization_mentions", "facility_mentions", "expected_action"),
    [
        (1, 2, RESOLUTION_CANDIDATE_REVIEW),
        (3, 2, RESOLUTION_CANDIDATE_AUTO_MERGE),
    ],
)
def test_component_merge_preserves_typed_relationship_endpoint(
    db_session: Session,
    project: Project,
    organization_mentions: int,
    facility_mentions: int,
    expected_action: str,
) -> None:
    organization = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="Acme Foods",
        mention_count=organization_mentions,
    )
    facility = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="food_facility",
        canonical_name="Acme Foods Plant",
        mention_count=facility_mentions,
    )
    customer = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="Customer",
    )
    db_session.add_all([organization, facility, customer])
    db_session.flush()
    db_session.add(
        RelationshipTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="supplies",
            display_name="Supplies",
            from_entity_type="organization",
            to_entity_type="organization",
            cardinality=CARDINALITY_MANY_TO_MANY,
        )
    )
    db_session.add(
        EntityRelationship(
            tenant_id=project.tenant_id,
            project_id=project.id,
            from_entity_id=organization.id,
            to_entity_id=customer.id,
            relationship_type="supplies",
        )
    )
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="*",
        version=1,
    )
    db_session.add(contract)
    db_session.flush()
    run = EntityResolutionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name="*",
        status="running",
        engine="learned_cross_encoder",
    )
    db_session.add(run)
    db_session.flush()
    ensure_baseline_entity_graph_revision(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
    )
    candidate = EntityResolutionCandidate(
        tenant_id=project.tenant_id,
        project_id=project.id,
        run_id=run.id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name="*",
        pair_key=":".join(sorted((str(organization.id), str(facility.id)))),
        source_entity_id=organization.id,
        candidate_entity_id=facility.id,
        source_kind="learned_auto",
        score=0.99,
        action=RESOLUTION_CANDIDATE_AUTO_MERGE,
        evidence={"outcome": "same_entity", "auto_merge_blocked_reasons": []},
    )

    validation = hold_relationship_collapsing_auto_merges(
        db_session,
        run=run,
        contract=contract,
        candidates=[candidate],
    )

    assert candidate.action == expected_action
    if expected_action == RESOLUTION_CANDIDATE_REVIEW:
        assert validation.held_for_review == 1
        assert candidate.evidence["auto_merge_blocked_reasons"] == [
            RELATIONSHIP_ENDPOINT_TYPE_BLOCK_REASON
        ]
        assert "canonical type food_facility" in candidate.explanation
        assert "relationships require organization" in candidate.explanation
    else:
        assert validation.held_for_review == 0
        assert candidate.evidence["auto_merge_blocked_reasons"] == []
    assert validation.blocked_as_cannot_link == 0
