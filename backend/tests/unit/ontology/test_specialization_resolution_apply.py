import uuid

import pytest
from sqlmodel import Session

from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_CANDIDATE_SPECIALIZATION,
    EntityResolutionCandidate,
    EntityResolutionRun,
)
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.runs.specialization_apply import (
    apply_specialization_relationships,
    existing_specialization_pairs,
)
from backend.modules.ontology.specialization import (
    SPECIALIZATION_RELATIONSHIP_TYPE,
    require_specialization_endpoints,
)


def test_existing_specialization_pairs_are_detected_before_proposal_creation(
    db_session: Session,
    project: Project,
) -> None:
    entities = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="facility",
            canonical_name=name,
        )
        for name in ("Child", "Existing parent", "New parent")
    ]
    db_session.add_all(entities)
    db_session.flush()
    db_session.add(
        EntityRelationship(
            tenant_id=project.tenant_id,
            project_id=project.id,
            from_entity_id=entities[0].id,
            to_entity_id=entities[1].id,
            relationship_type=SPECIALIZATION_RELATIONSHIP_TYPE,
        )
    )
    db_session.flush()
    run = EntityResolutionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=uuid.uuid4(),
        contract_version=1,
        entity_type_name="facility",
    )
    rows = [
        {
            "from_entity_id": str(entities[0].id),
            "to_entity_id": str(parent.id),
        }
        for parent in entities[1:]
    ]

    assert existing_specialization_pairs(db_session, run=run, rows=rows) == {
        (entities[0].id, entities[1].id)
    }

    candidate = EntityResolutionCandidate(
        tenant_id=project.tenant_id,
        project_id=project.id,
        run_id=run.id,
        contract_id=run.contract_id,
        contract_version=run.contract_version,
        entity_type_name=run.entity_type_name,
        pair_key=f"{entities[0].id}:{entities[1].id}",
        source_entity_id=entities[0].id,
        candidate_entity_id=entities[1].id,
        source_kind="test",
        score=0.99,
        action=RESOLUTION_CANDIDATE_SPECIALIZATION,
        evidence={"outcome": "specialization_left_to_right"},
    )
    assert apply_specialization_relationships(
        db_session,
        run=run,
        candidates=[candidate],
        actor_id=None,
    ) == {
        "specialization_relationships_created": 0,
        "specialization_relationships_existing": 1,
        "specialization_relationship_errors": 0,
    }


def test_branch_specialization_retry_recognizes_copied_endpoints(db_session, project):
    source, target = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="facility",
            canonical_name=name,
        )
        for name in ("Local facility", "Facility system")
    ]
    branch = ProjectBranch(tenant_id=project.tenant_id, project_id=project.id, name="Review")
    db_session.add_all([source, target, branch])
    db_session.commit()
    source_id, target_id, branch_id = source.id, target.id, branch.id
    project_id, tenant_id = project.id, project.tenant_id
    run = EntityResolutionRun(
        tenant_id=tenant_id,
        project_id=project_id,
        project_branch_id=branch_id,
        contract_id=uuid.uuid4(),
        contract_version=1,
        entity_type_name="facility",
    )
    candidate = EntityResolutionCandidate(
        tenant_id=tenant_id,
        project_id=project_id,
        project_branch_id=branch_id,
        run_id=run.id,
        contract_id=run.contract_id,
        contract_version=1,
        entity_type_name="facility",
        pair_key=f"{source_id}:{target_id}",
        source_entity_id=source_id,
        candidate_entity_id=target_id,
        source_kind="test",
        score=0.99,
        action=RESOLUTION_CANDIDATE_SPECIALIZATION,
        evidence={"outcome": "specialization_left_to_right"},
    )
    with project_branch_scope(branch_id):
        first = apply_specialization_relationships(
            db_session, run=run, candidates=[candidate], actor_id=None
        )
        assert first["specialization_relationships_created"] == 1
        db_session.commit()
        db_session.expunge_all()
        again = apply_specialization_relationships(
            db_session, run=run, candidates=[candidate], actor_id=None
        )
        assert again["specialization_relationships_created"] == 0
        assert again["specialization_relationships_existing"] == 1
        with pytest.raises(ValueError, match="cycle"):
            require_specialization_endpoints(
                db_session,
                tenant_id=tenant_id,
                project_id=project_id,
                from_entity_id=target_id,
                to_entity_id=source_id,
            )
