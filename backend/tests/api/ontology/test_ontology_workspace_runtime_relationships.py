from __future__ import annotations

from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.access.users import User
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    EntityTypeDefinition,
)
from backend.models.knowledge.identity_resolution import (
    GRAPH_REVISION_ACTIVE,
    EntityGraphRevision,
    EntityGraphRevisionMembership,
)
from backend.models.project_branches import ProjectBranch
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.models.workspaces.ontology import OntologyWorkspace
from backend.modules.permissions.role_lookup import role_id_for_key
from backend.tests.support.guest_access import define_dimension, restrict_record


def _runtime_workspace(db_session: Session, project: Project) -> OntologyWorkspace:
    workspace = OntologyWorkspace(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Runtime relationship coverage",
        settings_json={},
        created_by=project.owner_id,
    )
    db_session.add(workspace)
    db_session.commit()
    db_session.refresh(workspace)
    return workspace


def _seed_runtime_types(db_session: Session, project: Project) -> None:
    db_session.add_all(
        [
            EntityTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="outreach_case",
                display_name="Outreach Case",
                stratum=STRATUM_OPERATIONAL,
                operational_config={"states": ["new"]},
            ),
            EntityTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="person",
                display_name="Person",
            ),
        ]
    )


def _entity(
    project: Project,
    *,
    entity_type: str,
    name: str,
    properties: dict | None = None,
) -> Entity:
    return Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type=entity_type,
        canonical_name=name,
        properties=properties or {},
    )


def test_runtime_related_entities_exclude_unaccepted_relationships(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    workspace = _runtime_workspace(db_session, project)
    _seed_runtime_types(db_session, project)
    case = _entity(project, entity_type="outreach_case", name="Open case")
    accepted = _entity(project, entity_type="person", name="Accepted person")
    proposed = _entity(project, entity_type="person", name="Proposed person")
    db_session.add_all([case, accepted, proposed])
    db_session.commit()
    db_session.refresh(case)
    db_session.refresh(accepted)
    db_session.refresh(proposed)
    db_session.add_all(
        [
            EntityRelationship(
                tenant_id=project.tenant_id,
                project_id=project.id,
                from_entity_id=case.id,
                to_entity_id=accepted.id,
                relationship_type="assigned_to",
                properties={},
                review_status="accepted",
            ),
            EntityRelationship(
                tenant_id=project.tenant_id,
                project_id=project.id,
                from_entity_id=case.id,
                to_entity_id=proposed.id,
                relationship_type="assigned_to",
                properties={},
                review_status="proposed",
            ),
        ]
    )
    db_session.commit()

    res = admin_client.get(f"/api/ontology-workspaces/{workspace.id}/runtime")

    assert res.status_code == 200, res.text
    related = res.json()["objects"][0]["related_entities"]
    assert [item["canonical_name"] for item in related] == ["Accepted person"]


def test_runtime_related_entities_use_active_revision_canonical_endpoint(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    workspace = _runtime_workspace(db_session, project)
    _seed_runtime_types(db_session, project)
    case = _entity(project, entity_type="outreach_case", name="Canonical case")
    canonical_person = _entity(project, entity_type="person", name="Canonical person")
    duplicate_person = _entity(project, entity_type="person", name="Duplicate person")
    db_session.add_all([case, canonical_person, duplicate_person])
    db_session.commit()
    db_session.refresh(case)
    db_session.refresh(canonical_person)
    db_session.refresh(duplicate_person)

    revision = EntityGraphRevision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=1,
        status=GRAPH_REVISION_ACTIVE,
        source_kind="test",
    )
    db_session.add(revision)
    db_session.flush()
    db_session.add_all(
        [
            EntityRelationship(
                tenant_id=project.tenant_id,
                project_id=project.id,
                from_entity_id=case.id,
                to_entity_id=duplicate_person.id,
                relationship_type="assigned_to",
                properties={},
            ),
            EntityGraphRevisionMembership(
                tenant_id=project.tenant_id,
                project_id=project.id,
                revision_id=revision.id,
                canonical_entity_id=canonical_person.id,
                member_entity_id=duplicate_person.id,
                membership_status="merged",
            ),
        ]
    )
    project.active_entity_graph_revision_id = revision.id
    db_session.add(project)
    db_session.commit()

    res = admin_client.get(f"/api/ontology-workspaces/{workspace.id}/runtime")

    assert res.status_code == 200, res.text
    related = res.json()["objects"][0]["related_entities"]
    assert len(related) == 1
    assert related[0]["entity_id"] == str(canonical_person.id)
    assert related[0]["canonical_name"] == "Canonical person"
    assert related[0]["entity_id"] != str(duplicate_person.id)


def test_runtime_related_entities_exclude_branch_scoped_endpoint(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    workspace = _runtime_workspace(db_session, project)
    _seed_runtime_types(db_session, project)
    case = _entity(project, entity_type="outreach_case", name="Scoped raw case")
    canonical_person = _entity(project, entity_type="person", name="Canonical person")
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="runtime relationship scope",
        clock_at=utcnow(),
    )
    db_session.add_all([case, canonical_person, branch])
    db_session.commit()
    db_session.refresh(case)
    db_session.refresh(canonical_person)
    with project_branch_scope(branch.id):
        scoped_duplicate = _entity(project, entity_type="person", name="Scoped duplicate")
        scoped_duplicate.project_branch_id = branch.id
        db_session.add(scoped_duplicate)
        db_session.flush()
        db_session.add(
            EntityRelationship(
                tenant_id=project.tenant_id,
                project_id=project.id,
                project_branch_id=branch.id,
                from_entity_id=case.id,
                to_entity_id=scoped_duplicate.id,
                relationship_type="assigned_to",
                properties={},
            )
        )
        db_session.commit()

    res = admin_client.get(f"/api/ontology-workspaces/{workspace.id}/runtime")

    assert res.status_code == 200, res.text
    related = res.json()["objects"][0]["related_entities"]
    assert related == []


def test_runtime_related_relationship_requirement_withholds_from_viewer(
    user_client: TestClient,
    db_session: Session,
    project: Project,
    normal_user: User,
    admin_user: User,
) -> None:
    workspace = _runtime_workspace(db_session, project)
    normal_user.tenant_id = project.tenant_id
    db_session.add(normal_user)
    db_session.add(
        ProjectMember(
            project_id=project.id,
            user_id=normal_user.id,
            role_id=role_id_for_key(db_session, key="viewer", tenant_id=None),
            added_by=admin_user.id,
        )
    )
    _seed_runtime_types(db_session, project)
    case = _entity(project, entity_type="outreach_case", name="Restricted case")
    person = _entity(project, entity_type="person", name="Visible person")
    db_session.add_all([case, person])
    db_session.commit()
    db_session.refresh(case)
    db_session.refresh(person)
    relationship = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=case.id,
        to_entity_id=person.id,
        relationship_type="secret_assignment",
        properties={"secret": "raw relationship value"},
    )
    db_session.add(relationship)
    db_session.flush()
    keys = define_dimension(db_session, project, "runtime-edge", ["staff"])
    restrict_record(db_session, keys, "entity_relationships", relationship.id, "staff")
    db_session.commit()

    res = user_client.get(f"/api/ontology-workspaces/{workspace.id}/runtime")

    assert res.status_code == 200, res.text
    related = res.json()["objects"][0]["related_entities"]
    assert related == []
    assert "raw relationship value" not in res.text
