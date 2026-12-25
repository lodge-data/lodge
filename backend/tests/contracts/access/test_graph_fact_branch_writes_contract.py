"""Accepted branch relationships retain provenance without mutating Main endpoints."""

import uuid

from sqlmodel import select
from tests.unit.network.test_graph_fact_proposals import _entities

from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.ontology_relationship_contributions import (
    OntologyRelationshipContribution,
)
from backend.models.project_branches import ProjectBranch
from backend.modules.ontology.graph_facts.service import (
    accept_graph_fact_proposal,
    upsert_graph_fact_proposal,
)


def test_acceptance_copies_inherited_endpoints_and_preserves_main(db_session, project, admin_user):
    source, target = _entities(db_session, project)
    branch = ProjectBranch(tenant_id=project.tenant_id, project_id=project.id, name="Review")
    db_session.add(branch)
    db_session.commit()
    source_id, target_id, branch_id = source.id, target.id, branch.id
    project_id, tenant_id, actor_id = project.id, project.tenant_id, admin_user.id
    original_times = {entity.id: entity.updated_at for entity in (source, target)}
    accepted_edges = []
    with project_branch_scope(branch_id):
        for key in ("first", "second"):
            # A later proposal can still use the caller's original Main IDs.
            db_session.expunge_all()
            proposal = upsert_graph_fact_proposal(
                db_session,
                tenant_id=tenant_id,
                project_id=project_id,
                fact_kind="relationship",
                proposal_key=key,
                title="Verified relationship",
                from_entity_id=source_id,
                to_entity_id=target_id,
                relationship_type="works_at",
                proposed_by=actor_id,
            ).proposal
            accepted = accept_graph_fact_proposal(
                db_session,
                proposal.id,
                tenant_id=tenant_id,
                project_id=project_id,
                actor_id=actor_id,
            )
            db_session.commit()
            edge = db_session.get(EntityRelationship, accepted.relationship_id)
            assert edge.project_branch_id == branch_id
            assert edge.from_entity_id != source_id
            assert edge.to_entity_id != target_id
            for endpoint in (edge.from_entity_id, edge.to_entity_id):
                assert db_session.get(Entity, endpoint).project_branch_id == branch_id
            contribution = db_session.get(
                OntologyRelationshipContribution, accepted.relationship_contribution_id
            )
            assert contribution.from_entity_id == edge.from_entity_id
            assert contribution.to_entity_id == edge.to_entity_id
            assert uuid.UUID(accepted.accepted_payload["from_entity_id"]) == edge.from_entity_id
            accepted_edges.append(edge.id)
        assert len(set(accepted_edges)) == 1
    db_session.expunge_all()
    for entity_id, updated_at in original_times.items():
        original = db_session.get(Entity, entity_id)
        assert original.project_branch_id is None
        assert original.updated_at == updated_at
    assert db_session.exec(select(EntityRelationship)).all() == []
