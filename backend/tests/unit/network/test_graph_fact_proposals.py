"""Unit coverage for ontology graph fact proposal decisions."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, col, select

from backend.core.ontology.provenance.properties import summarize_entity_property_provenance
from backend.core.ontology.registry.core import create_entity
from backend.core.ontology.registry.relationships import create_relationship
from backend.models.knowledge.entities import EntityRelationship
from backend.models.knowledge.entity_profiles import EntityProfile
from backend.models.knowledge.ontology_relationship_contributions import (
    OntologyRelationshipContribution,
)
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.assets import AssetKind
from backend.modules.ontology.entity_profiles.service import ensure_entity_profile
from backend.modules.ontology.graph_facts.service import (
    GRAPH_FACT_MANUAL_PROJECTOR_ID,
    InvalidGraphFactProposalError,
    accept_graph_fact_proposal,
    list_graph_fact_proposals,
    reject_graph_fact_proposal,
    repair_accepted_graph_fact_proposal,
    upsert_graph_fact_proposal,
)
from backend.modules.ontology.projection.contract import start_projection_run
from backend.modules.ontology.relationship_contributions.service import (
    delete_stale_relationship_contributions,
    upsert_relationship_contribution,
)

pytestmark = pytest.mark.unit


def _envelope(session: Session, project: Project, *, projector_id: str = "test_projector"):
    return start_projection_run(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.DATATABLE,
        source_asset_id=project.id,
        source_locator={"row_key": "row-1", "identity": {"id": "A1"}},
        trigger_kind="test",
        projector_id=projector_id,
        write_scope=f"{projector_id}:{project.id}",
        confidence=0.7,
        stage_statuses={"entity_projection": {"status": "running"}},
    )


def _entities(session: Session, project: Project):
    _run, envelope = _envelope(session, project)
    source = create_entity(
        session,
        project.id,
        "person",
        "Ada",
        projection_envelope=envelope,
    )
    target = create_entity(
        session,
        project.id,
        "organization",
        "Lovelace Lab",
        projection_envelope=envelope,
    )
    session.flush()
    return source, target


def test_accepting_relationship_proposal_creates_contribution(
    db_session: Session,
    project: Project,
    admin_user,
) -> None:
    source, target = _entities(db_session, project)
    result = upsert_graph_fact_proposal(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        fact_kind="relationship",
        title="Ada works at Lovelace Lab",
        proposed_payload={"properties": {"role": "researcher"}},
        from_entity_id=source.id,
        to_entity_id=target.id,
        relationship_type="works_at",
        proposed_by=admin_user.id,
        confidence=0.81,
    )

    assert result.proposal.source_asset_kind == AssetKind.ENTITY.value
    assert result.proposal.source_asset_id == source.id
    assert result.proposal.projector_id == GRAPH_FACT_MANUAL_PROJECTOR_ID
    assert result.proposal.write_scope.startswith(f"{GRAPH_FACT_MANUAL_PROJECTOR_ID}:proposal:")

    accepted = accept_graph_fact_proposal(
        db_session,
        result.proposal.id,
        tenant_id=project.tenant_id,
        project_id=project.id,
        actor_id=admin_user.id,
        note="verified",
    )
    db_session.commit()

    assert accepted.status == "accepted"
    assert accepted.relationship_id is not None
    relationship = db_session.get(EntityRelationship, accepted.relationship_id)
    assert relationship is not None
    assert relationship.review_status == "accepted"
    assert relationship.properties["_review"]["status"] == "accepted"
    contribution = db_session.get(
        OntologyRelationshipContribution,
        accepted.relationship_contribution_id,
    )
    assert contribution is not None
    assert contribution.review_status == "accepted"
    assert contribution.relationship_properties["role"] == "researcher"


def test_repairing_accepted_relationship_removes_only_its_support(
    db_session: Session,
    project: Project,
    admin_user,
) -> None:
    source, target = _entities(db_session, project)
    accepted = []
    for proposal_key in ("support-a", "support-b"):
        result = upsert_graph_fact_proposal(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            fact_kind="relationship",
            proposal_key=proposal_key,
            title="Ada works at Lovelace Lab",
            from_entity_id=source.id,
            to_entity_id=target.id,
            relationship_type="works_at",
            proposed_by=admin_user.id,
        )
        accepted.append(
            accept_graph_fact_proposal(
                db_session,
                result.proposal.id,
                tenant_id=project.tenant_id,
                project_id=project.id,
                actor_id=admin_user.id,
            )
        )
    relationship_id = accepted[0].relationship_id
    first_contribution_id = accepted[0].relationship_contribution_id
    assert relationship_id == accepted[1].relationship_id

    first = repair_accepted_graph_fact_proposal(
        db_session,
        accepted[0].id,
        tenant_id=project.tenant_id,
        project_id=project.id,
        actor_id=admin_user.id,
        note="first source was wrong",
    )
    assert first.status == "rejected"
    assert first.review_policy["resolution_disposition"] == "corrected"
    assert db_session.get(EntityRelationship, relationship_id) is not None
    assert (
        db_session.get(
            OntologyRelationshipContribution,
            first_contribution_id,
        )
        is None
    )

    repair_accepted_graph_fact_proposal(
        db_session,
        accepted[1].id,
        tenant_id=project.tenant_id,
        project_id=project.id,
        actor_id=admin_user.id,
        note="second source was wrong",
    )
    assert db_session.get(EntityRelationship, relationship_id) is None


def test_repairing_specialization_direction_accepts_replacement(
    db_session: Session,
    project: Project,
    admin_user,
) -> None:
    source, target = _entities(db_session, project)
    result = upsert_graph_fact_proposal(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        fact_kind="relationship",
        title="Incorrect specialization",
        from_entity_id=source.id,
        to_entity_id=target.id,
        relationship_type="specialization_of",
        proposed_by=admin_user.id,
    )
    accepted = accept_graph_fact_proposal(
        db_session,
        result.proposal.id,
        tenant_id=project.tenant_id,
        project_id=project.id,
        actor_id=admin_user.id,
    )
    left_id, right_id = sorted((source.id, target.id), key=str)
    original_outcome = (
        "specialization_left_to_right"
        if accepted.from_entity_id == left_id
        else "specialization_right_to_left"
    )
    corrected_outcome = (
        "specialization_right_to_left"
        if original_outcome == "specialization_left_to_right"
        else "specialization_left_to_right"
    )
    original_relationship_id = accepted.relationship_id

    repaired = repair_accepted_graph_fact_proposal(
        db_session,
        accepted.id,
        tenant_id=project.tenant_id,
        project_id=project.id,
        actor_id=admin_user.id,
        note="Direction was reversed.",
        resolved_outcome=corrected_outcome,
    )

    replacement = db_session.get(
        type(repaired),
        uuid.UUID(repaired.review_policy["replacement_proposal_id"]),
    )
    assert replacement is not None
    assert replacement.status == "manual_asserted"
    assert replacement.from_entity_id == accepted.to_entity_id
    assert replacement.to_entity_id == accepted.from_entity_id
    assert db_session.get(EntityRelationship, original_relationship_id) is None
    assert db_session.get(EntityRelationship, replacement.relationship_id) is not None


def test_accepting_proposal_rejects_source_run_from_another_project(
    db_session: Session,
    project: Project,
    admin_user,
) -> None:
    source, target = _entities(db_session, project)
    other_project = Project(
        name="Other Project",
        description="same tenant isolation regression",
        owner_id=admin_user.id,
    )
    db_session.add(other_project)
    db_session.flush()
    other_run, _other_envelope = start_projection_run(
        db_session,
        tenant_id=project.tenant_id,
        project_id=other_project.id,
        source_asset_kind=AssetKind.DATATABLE,
        source_asset_id=other_project.id,
        source_locator={"row_key": "row-1"},
        trigger_kind="test",
        projector_id="foreign_projector",
        write_scope=f"foreign_projector:{other_project.id}",
    )
    result = upsert_graph_fact_proposal(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        fact_kind="relationship",
        title="Foreign source run candidate",
        from_entity_id=source.id,
        to_entity_id=target.id,
        relationship_type="works_at",
        proposed_by=admin_user.id,
    )
    result.proposal.projection_run_id = other_run.id
    db_session.add(result.proposal)
    db_session.flush()

    with pytest.raises(
        InvalidGraphFactProposalError,
        match="projection_run_id does not belong to this project and tenant",
    ):
        accept_graph_fact_proposal(
            db_session,
            result.proposal.id,
            tenant_id=project.tenant_id,
            project_id=project.id,
            actor_id=admin_user.id,
        )


def test_accepting_proposal_rejects_missing_source_run(
    db_session: Session,
    project: Project,
    admin_user,
) -> None:
    source, target = _entities(db_session, project)
    result = upsert_graph_fact_proposal(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        fact_kind="relationship",
        title="Missing source run candidate",
        from_entity_id=source.id,
        to_entity_id=target.id,
        relationship_type="works_at",
        proposed_by=admin_user.id,
    )
    result.proposal.projection_run_id = uuid.uuid4()

    with pytest.raises(
        InvalidGraphFactProposalError,
        match="projection_run_id does not belong to this project and tenant",
    ):
        accept_graph_fact_proposal(
            db_session,
            result.proposal.id,
            tenant_id=project.tenant_id,
            project_id=project.id,
            actor_id=admin_user.id,
        )


def test_upserting_proposal_rejects_source_asset_from_another_project(
    db_session: Session,
    project: Project,
    admin_user,
) -> None:
    source, target = _entities(db_session, project)
    other_project = Project(
        name="Other Source Project",
        description="source asset isolation regression",
        owner_id=admin_user.id,
    )
    db_session.add(other_project)
    db_session.flush()
    other_table = DataTable(
        project_id=other_project.id,
        display_name="Other table",
        pg_table_name=f"data_{other_project.id.hex[:8]}_source",
    )
    db_session.add(other_table)
    db_session.flush()

    with pytest.raises(
        InvalidGraphFactProposalError,
        match="source asset does not belong to this project and tenant",
    ):
        upsert_graph_fact_proposal(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            fact_kind="relationship",
            title="Foreign source asset candidate",
            source_asset_kind=AssetKind.DATATABLE,
            source_asset_id=other_table.id,
            source_locator={"row_key": "row-1"},
            from_entity_id=source.id,
            to_entity_id=target.id,
            relationship_type="works_at",
            proposed_by=admin_user.id,
        )


def test_rejected_proposal_suppresses_duplicate_future_proposals(
    db_session: Session,
    project: Project,
    admin_user,
) -> None:
    source, target = _entities(db_session, project)
    first = upsert_graph_fact_proposal(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        fact_kind="relationship",
        title="Duplicate candidate",
        from_entity_id=source.id,
        to_entity_id=target.id,
        relationship_type="related_to",
        proposed_by=admin_user.id,
    )
    first.proposal.status = "rejected"
    first.proposal.decided_by = admin_user.id
    db_session.add(first.proposal)
    db_session.flush()

    duplicate = upsert_graph_fact_proposal(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        fact_kind="relationship",
        title="Duplicate candidate",
        from_entity_id=source.id,
        to_entity_id=target.id,
        relationship_type="related_to",
        proposed_by=admin_user.id,
    )

    assert duplicate.suppressed is True
    assert duplicate.proposal.id == first.proposal.id
    assert len(list_graph_fact_proposals(db_session, tenant_id=project.tenant_id)) == 1


def test_unprotected_rejection_can_be_reproposed(
    db_session: Session,
    project: Project,
    admin_user,
) -> None:
    source, target = _entities(db_session, project)
    first = upsert_graph_fact_proposal(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        fact_kind="relationship",
        title="Reopenable candidate",
        from_entity_id=source.id,
        to_entity_id=target.id,
        relationship_type="related_to",
        proposed_by=admin_user.id,
    )

    reject_graph_fact_proposal(
        db_session,
        first.proposal.id,
        tenant_id=project.tenant_id,
        project_id=project.id,
        actor_id=admin_user.id,
        protected=False,
    )
    reopened = upsert_graph_fact_proposal(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        fact_kind="relationship",
        title="Reopenable candidate",
        from_entity_id=source.id,
        to_entity_id=target.id,
        relationship_type="related_to",
        proposed_by=admin_user.id,
    )

    assert reopened.suppressed is False
    assert reopened.proposal.id == first.proposal.id
    assert reopened.proposal.status == "proposed"


def test_manual_relationship_assertion_survives_automated_cleanup(
    db_session: Session,
    project: Project,
    admin_user,
) -> None:
    source, target = _entities(db_session, project)
    result = upsert_graph_fact_proposal(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        fact_kind="relationship",
        title="Manual assertion",
        from_entity_id=source.id,
        to_entity_id=target.id,
        relationship_type="works_at",
        proposed_by=admin_user.id,
    )
    manual = accept_graph_fact_proposal(
        db_session,
        result.proposal.id,
        tenant_id=project.tenant_id,
        project_id=project.id,
        actor_id=admin_user.id,
        manual_assertion=True,
    )
    assert manual.relationship_id is not None
    relationship = db_session.get(EntityRelationship, manual.relationship_id)
    assert relationship is not None

    _run, automated_envelope = _envelope(
        db_session,
        project,
        projector_id="tabular_relationship_join:test",
    )
    automated_edge = create_relationship(
        db_session,
        project.id,
        source.id,
        target.id,
        "works_at",
        projection_envelope=automated_envelope,
    )
    upsert_relationship_contribution(
        db_session,
        project_id=project.id,
        relationship=automated_edge,
        contribution_key="auto",
        relationship_type="works_at",
        from_entity_id=source.id,
        to_entity_id=target.id,
        projection_envelope=automated_envelope,
    )

    deleted_contributions, deleted_edges = delete_stale_relationship_contributions(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        projector_id="tabular_relationship_join:test",
        write_scope=f"tabular_relationship_join:test:{project.id}",
        active_contribution_keys=[],
    )
    db_session.flush()

    assert deleted_contributions == 1
    assert deleted_edges == 0
    assert db_session.get(EntityRelationship, relationship.id) is not None
    manual_contribution = db_session.get(
        OntologyRelationshipContribution,
        manual.relationship_contribution_id,
    )
    assert manual_contribution is not None
    assert manual_contribution.projector_id == GRAPH_FACT_MANUAL_PROJECTOR_ID


def test_manual_asserted_proposal_is_terminal(
    db_session: Session,
    project: Project,
    admin_user,
) -> None:
    source, target = _entities(db_session, project)
    result = upsert_graph_fact_proposal(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        fact_kind="relationship",
        title="Manual assertion",
        from_entity_id=source.id,
        to_entity_id=target.id,
        relationship_type="works_at",
        proposed_by=admin_user.id,
    )
    manual = accept_graph_fact_proposal(
        db_session,
        result.proposal.id,
        tenant_id=project.tenant_id,
        project_id=project.id,
        actor_id=admin_user.id,
        manual_assertion=True,
    )

    with pytest.raises(InvalidGraphFactProposalError):
        accept_graph_fact_proposal(
            db_session,
            manual.id,
            tenant_id=project.tenant_id,
            project_id=project.id,
            actor_id=admin_user.id,
        )


def test_profile_fact_acceptance_updates_profile_and_provenance(
    db_session: Session,
    project: Project,
    admin_user,
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        "backend.modules.ontology.entity_profiles.service._llm_generated_summary",
        lambda *args, **kwargs: None,
    )
    source, _target = _entities(db_session, project)
    result = upsert_graph_fact_proposal(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        fact_kind="profile_fact",
        title="Set risk tier",
        target_entity_id=source.id,
        property_name="risk_tier",
        proposed_value="high",
        proposed_by=admin_user.id,
    )

    accepted = accept_graph_fact_proposal(
        db_session,
        result.proposal.id,
        tenant_id=project.tenant_id,
        project_id=project.id,
        actor_id=admin_user.id,
        note="reviewed",
    )
    db_session.commit()

    profile = db_session.scalars(
        select(EntityProfile).where(col(EntityProfile.entity_id) == source.id)
    ).one()
    assert accepted.status == "accepted"
    assert profile.profile_properties["risk_tier"] == "high"
    ensure_entity_profile(db_session, source)
    db_session.commit()
    summary = summarize_entity_property_provenance(
        db_session,
        entity_id=source.id,
        tenant_id=project.tenant_id,
        project_id=project.id,
        project_branch_id=None,
    )
    assert summary["risk_tier"]["evidence_count"] == 1
