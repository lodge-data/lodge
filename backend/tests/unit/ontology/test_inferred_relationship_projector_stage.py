"""Unit coverage for inferred relationship projection stages."""

from __future__ import annotations

import pytest
from sqlmodel import Session, col, select

from backend.core.ontology.registry.core import create_entity
from backend.core.ontology.registry.relationships import create_relationship
from backend.models.knowledge.entities import EntityRelationship
from backend.models.knowledge.ontology_entity_contributions import OntologyEntityContribution
from backend.models.knowledge.ontology_graph_fact_proposals import OntologyGraphFactProposal
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.ontology.inferred_relationships.projectors import (
    RelationshipInferenceResult,
    inferred_relationship_proposal_key,
    run_inferred_relationship_projection_stage,
)
from backend.tests.unit.ontology.inferred_relationship_projector_helpers import (
    FakeInferenceAdapter,
    add_contribution,
    enable_works_at_inference,
    projection,
    seed_entities,
)

pytestmark = pytest.mark.unit


def test_candidate_generation_is_bounded_before_model_calls(
    db_session: Session,
    project: Project,
) -> None:
    enable_works_at_inference(db_session, project, policy={"candidate_limit": 1})
    seed_entities(db_session, project)
    projection_run, _envelope = projection(db_session, project)
    adapter = FakeInferenceAdapter(
        RelationshipInferenceResult(
            relationship_exists=True,
            confidence=0.91,
            rationale="The profile evidence supports employment.",
            evidence_summary="Ada is listed as a researcher at Lovelace Lab.",
            properties={"role": "researcher"},
        )
    )

    summary = run_inferred_relationship_projection_stage(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        projection_run=projection_run,
        actor_id=None,
        adapter=adapter,
    )

    assert summary.candidate_pairs_considered == 2
    assert summary.candidate_pairs_sent == 1
    assert summary.candidate_pairs_blocked == 1
    assert summary.model_calls == 1
    assert len(adapter.calls) == 1
    assert summary.proposals_created == 1
    proposal = db_session.scalars(select(OntologyGraphFactProposal)).one()
    assert proposal.evidence_locator is not None
    assert proposal.status == "proposed"
    assert proposal.rationale == "The profile evidence supports employment."
    assert proposal.evidence_summary == "Ada is listed as a researcher at Lovelace Lab."
    assert proposal.projector_id is not None
    assert proposal.projector_id.startswith("inferred_relationship_proposer:")


def test_inferred_relationship_evidence_falls_back_to_rationale_without_json(
    db_session: Session,
    project: Project,
) -> None:
    enable_works_at_inference(db_session, project, policy={"candidate_limit": 1})
    seed_entities(db_session, project)
    projection_run, _envelope = projection(db_session, project)
    adapter = FakeInferenceAdapter(
        RelationshipInferenceResult(
            relationship_exists=True,
            confidence=0.91,
            rationale="The profiles identify Ada as a researcher connected to the lab.",
            evidence_summary='{"from": {"display_name": "Ada Lovelace"}}',
        )
    )

    summary = run_inferred_relationship_projection_stage(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        projection_run=projection_run,
        actor_id=None,
        adapter=adapter,
    )

    assert summary.proposals_created == 1
    proposal = db_session.scalars(select(OntologyGraphFactProposal)).one()
    assert not proposal.evidence_summary.startswith("{")
    assert "The profiles identify Ada" in proposal.evidence_summary


def test_candidate_generation_uses_source_asset_when_locators_are_absent(
    db_session: Session,
    project: Project,
) -> None:
    enable_works_at_inference(db_session, project, policy={"candidate_limit": 10})
    _run, envelope = projection(db_session, project)
    ada = create_entity(
        db_session,
        project.id,
        "person",
        "Ada Lovelace",
        projection_envelope=envelope,
    )
    lab = create_entity(
        db_session,
        project.id,
        "organization",
        "Lovelace Lab",
        projection_envelope=envelope,
    )
    db_session.add_all(
        [
            OntologyEntityContribution(
                tenant_id=project.tenant_id,
                project_id=project.id,
                source_asset_kind=AssetKind.DATATABLE.value,
                source_asset_id=project.id,
                contribution_key=f"{ada.id}:source",
                extractor_id="test",
                entity_type="person",
                entity_name="Ada Lovelace",
                canonical_entity_id=ada.id,
                status="projected",
                write_scope="test_entity_projector",
            ),
            OntologyEntityContribution(
                tenant_id=project.tenant_id,
                project_id=project.id,
                source_asset_kind=AssetKind.DATATABLE.value,
                source_asset_id=project.id,
                contribution_key=f"{lab.id}:source",
                extractor_id="test",
                entity_type="organization",
                entity_name="Lovelace Lab",
                canonical_entity_id=lab.id,
                status="projected",
                write_scope="test_entity_projector",
            ),
        ]
    )
    db_session.flush()
    projection_run, _envelope = projection(db_session, project)
    adapter = FakeInferenceAdapter(
        RelationshipInferenceResult(
            relationship_exists=True,
            confidence=0.91,
            rationale="The same source asset supports the relationship.",
        )
    )

    summary = run_inferred_relationship_projection_stage(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        projection_run=projection_run,
        actor_id=None,
        adapter=adapter,
    )

    assert summary.candidate_pairs_considered == 1
    assert summary.candidate_pairs_sent == 1
    assert adapter.calls == [(ada.id, lab.id)]


def test_inferred_relationship_proposal_title_is_clamped(
    db_session: Session,
    project: Project,
) -> None:
    enable_works_at_inference(db_session, project, policy={"candidate_limit": 10})
    _run, envelope = projection(db_session, project)
    long_person_name = "Ada " + ("Lovelace " * 30)
    long_org_name = "Analytical Engine Research Collective " + ("International " * 20)
    person = create_entity(
        db_session,
        project.id,
        "person",
        long_person_name,
        projection_envelope=envelope,
    )
    org = create_entity(
        db_session,
        project.id,
        "organization",
        long_org_name,
        projection_envelope=envelope,
    )
    add_contribution(
        db_session,
        project=project,
        entity_id=person.id,
        entity_type="person",
        entity_name=long_person_name,
        locator={"row": 1},
    )
    add_contribution(
        db_session,
        project=project,
        entity_id=org.id,
        entity_type="organization",
        entity_name=long_org_name,
        locator={"row": 1},
    )
    db_session.flush()
    projection_run, _envelope = projection(db_session, project)
    adapter = FakeInferenceAdapter(
        RelationshipInferenceResult(
            relationship_exists=True,
            confidence=0.91,
            rationale="The same source asset supports the relationship.",
        )
    )

    summary = run_inferred_relationship_projection_stage(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        projection_run=projection_run,
        actor_id=None,
        adapter=adapter,
    )

    assert summary.proposals_created == 1
    proposal = db_session.scalars(select(OntologyGraphFactProposal)).one()
    assert len(proposal.title) <= 256
    assert proposal.title.endswith("...")


def test_existing_relationship_blocks_model_call(
    db_session: Session,
    project: Project,
) -> None:
    enable_works_at_inference(db_session, project)
    ada, _grace, lab = seed_entities(db_session, project)
    projection_run, envelope = projection(db_session, project)
    create_relationship(
        db_session,
        project.id,
        ada.id,
        lab.id,
        "works_at",
        projection_envelope=envelope,
    )
    adapter = FakeInferenceAdapter(
        RelationshipInferenceResult(
            relationship_exists=True,
            confidence=0.95,
            rationale="Should not be called for the existing edge.",
        )
    )

    summary = run_inferred_relationship_projection_stage(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        projection_run=projection_run,
        actor_id=None,
        adapter=adapter,
    )

    assert (ada.id, lab.id) not in adapter.calls
    assert summary.candidate_pairs_blocked >= 1
    assert summary.model_calls == 1
    assert summary.proposals_created == 1


def test_protected_duplicate_proposal_blocks_model_call(
    db_session: Session,
    project: Project,
) -> None:
    enable_works_at_inference(db_session, project)
    ada, _grace, lab = seed_entities(db_session, project)
    proposal_key = inferred_relationship_proposal_key(
        relationship_type="works_at",
        from_entity_id=ada.id,
        to_entity_id=lab.id,
    )
    db_session.add(
        OntologyGraphFactProposal(
            tenant_id=project.tenant_id,
            project_id=project.id,
            proposal_key=proposal_key,
            fact_kind="relationship",
            status="rejected",
            protected=True,
            title="Rejected duplicate",
            from_entity_id=ada.id,
            to_entity_id=lab.id,
            relationship_type="works_at",
        )
    )
    projection_run, _envelope = projection(db_session, project)
    adapter = FakeInferenceAdapter(
        RelationshipInferenceResult(
            relationship_exists=True,
            confidence=0.9,
            rationale="Only the unblocked pair should reach the model.",
        )
    )

    summary = run_inferred_relationship_projection_stage(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        projection_run=projection_run,
        actor_id=None,
        adapter=adapter,
    )

    assert (ada.id, lab.id) not in adapter.calls
    assert summary.candidate_pairs_sent == 1
    assert summary.proposals_created == 1


def test_low_confidence_result_does_not_write_proposal(
    db_session: Session,
    project: Project,
) -> None:
    enable_works_at_inference(db_session, project, policy={"confidence_threshold": 0.8})
    seed_entities(db_session, project)
    projection_run, _envelope = projection(db_session, project)
    adapter = FakeInferenceAdapter(
        RelationshipInferenceResult(
            relationship_exists=True,
            confidence=0.4,
            rationale="Weak evidence.",
        )
    )

    summary = run_inferred_relationship_projection_stage(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        projection_run=projection_run,
        actor_id=None,
        adapter=adapter,
    )

    assert summary.below_threshold == 2
    assert summary.proposals_created == 0
    assert db_session.scalars(select(OntologyGraphFactProposal)).all() == []


def test_auto_accept_requires_explicit_policy_permission(
    db_session: Session,
    project: Project,
    admin_user,
) -> None:
    enable_works_at_inference(
        db_session,
        project,
        policy={
            "candidate_limit": 1,
            "confidence_threshold": 0.7,
            "auto_accept": True,
            "auto_accept_threshold": 0.9,
        },
    )
    seed_entities(db_session, project)
    projection_run, _envelope = projection(db_session, project)
    adapter = FakeInferenceAdapter(
        RelationshipInferenceResult(
            relationship_exists=True,
            confidence=0.93,
            rationale="High confidence from profile evidence.",
            properties={"source": "profile"},
        )
    )

    summary = run_inferred_relationship_projection_stage(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        projection_run=projection_run,
        actor_id=admin_user.id,
        adapter=adapter,
    )

    assert summary.auto_accepted == 1
    proposal = db_session.scalars(select(OntologyGraphFactProposal)).one()
    assert proposal.status == "accepted"
    relationship = db_session.scalars(
        select(EntityRelationship).where(col(EntityRelationship.relationship_type) == "works_at")
    ).one()
    assert relationship.review_status == "accepted"
    assert relationship.properties["_review"]["status"] == "accepted"
