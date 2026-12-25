from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.access.users import User
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    EntityTypeDefinition,
)
from backend.models.knowledge.ontology_operations import OntologyObjectState
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.ontology.operations import create_operation_run, create_operation_type


def _create_ontology_workspace(
    admin_client: TestClient,
    project: Project,
    *,
    name: str = "Seed via from-workspace",
) -> dict:
    res = admin_client.get(f"/api/ontology-workspaces/{project.id}")
    assert res.status_code == 200, res.text
    return res.json()


def test_from_workspace_seeds_conversation_with_operations_kind(
    admin_client: TestClient,
    project: Project,
) -> None:
    workspace = _create_ontology_workspace(admin_client, project)

    res = admin_client.post(
        "/api/research/conversations/from-workspace",
        json={
            "workspace_kind": "ontology",
            "workspace_id": workspace["id"],
            "mode": "build",
        },
    )

    assert res.status_code == 201, res.text
    conversation = res.json()
    assert conversation["seeded_workspace_kind"] == "ontology"
    assert conversation["seeded_workspace_id"] == workspace["id"]


def test_from_workspace_404s_on_unknown_operations_id(
    admin_client: TestClient,
) -> None:
    res = admin_client.post(
        "/api/research/conversations/from-workspace",
        json={
            "workspace_kind": "ontology",
            "workspace_id": str(uuid.uuid4()),
            "mode": "build",
        },
    )

    assert res.status_code == 404


def test_ontology_workspace_rejects_oversized_settings_json(
    admin_client: TestClient,
    project: Project,
) -> None:
    res = admin_client.patch(
        f"/api/ontology-workspaces/{project.id}",
        json={"settings_json": {"notes": "x" * (2 * 1024 * 1024)}},
    )

    assert res.status_code == 413
    assert res.json()["detail"] == "settings_json exceeds 2097152 bytes"


def test_ontology_workspace_runtime_lists_operational_instances(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    workspace = _create_ontology_workspace(admin_client, project, name="Parish outreach")
    db_session.add_all(
        [
            EntityTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="parish_outreach_case",
                display_name="Parish Outreach Case",
                stratum=STRATUM_OPERATIONAL,
                operational_config={
                    "enabled": True,
                    "initial_state": "needs_review",
                    "states": [
                        {"name": "needs_review", "display_name": "Needs Review"},
                        {"name": "sent", "display_name": "Sent", "terminal": True},
                    ],
                },
            ),
            EntityTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="parish",
                display_name="Parish",
            ),
            EntityTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="person",
                display_name="Person",
            ),
        ]
    )
    case = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="parish_outreach_case",
        canonical_name="St. Mary outreach",
        properties={
            "parish_name": "St. Mary",
            "recipients": [
                {"name": "Fr. Quennell", "email": "priest@example.org", "role": "priest"}
            ],
        },
    )
    db_session.add(case)
    parish = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="parish",
        canonical_name="St. Mary Parish",
        properties={},
    )
    priest = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Fr. Quennell",
        properties={"email": "priest@example.org"},
    )
    db_session.add_all([parish, priest])
    db_session.commit()
    db_session.refresh(case)
    db_session.refresh(parish)
    db_session.refresh(priest)
    db_session.add_all(
        [
            EntityRelationship(
                tenant_id=project.tenant_id,
                project_id=project.id,
                from_entity_id=case.id,
                to_entity_id=parish.id,
                relationship_type="outreach_for",
                properties={},
            ),
            EntityRelationship(
                tenant_id=project.tenant_id,
                project_id=project.id,
                from_entity_id=case.id,
                to_entity_id=priest.id,
                relationship_type="drafted_to",
                properties={"role": "priest"},
            ),
        ]
    )
    db_session.add(
        OntologyObjectState(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_id=case.id,
            entity_type="parish_outreach_case",
            state="needs_review",
            state_context={},
        )
    )
    operation_type = create_operation_type(
        db_session,
        project=project,
        name="send_outreach_email",
        display_name="Send outreach email",
        target_entity_type="parish_outreach_case",
        approval_policy={"requires_approval": True, "required_role": "editor"},
        execution_adapter="email",
        actor_id=admin_user.id,
    )
    create_operation_run(
        db_session,
        operation_type=operation_type,
        target_entity=case,
        parameters={},
        actor_id=admin_user.id,
        proposed_by_kind="agent",
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )
    db_session.commit()

    res = admin_client.get(f"/api/ontology-workspaces/{workspace['id']}/runtime")

    assert res.status_code == 200, res.text
    payload = res.json()
    assert payload["object_types"][0]["name"] == "parish_outreach_case"
    assert payload["object_types"][0]["pending_approval_count"] == 1
    assert payload["objects"][0]["canonical_name"] == "St. Mary outreach"
    assert payload["objects"][0]["state"] == "needs_review"
    assert payload["objects"][0]["pending_approval_count"] == 1
    assert payload["objects"][0]["latest_operation"]["operation_name"] == "send_outreach_email"
    related = payload["objects"][0]["related_entities"]
    assert {item["canonical_name"] for item in related} == {"St. Mary Parish", "Fr. Quennell"}
    assert {item["relationship_type"] for item in related} == {"outreach_for", "drafted_to"}
    assert payload["objects"][0]["related_entities_truncated"] is False


def test_ontology_workspace_runtime_caps_related_entities_per_object(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    workspace = _create_ontology_workspace(admin_client, project, name="Runtime related cap")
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
    case = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="outreach_case",
        canonical_name="Large outreach case",
        properties={},
    )
    people = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="person",
            canonical_name=f"Person {idx:02d}",
            properties={},
            archived_at=datetime(2026, 1, 1, tzinfo=timezone.utc) if idx < 5 else None,
        )
        for idx in range(31)
    ]
    db_session.add(case)
    db_session.add_all(people)
    db_session.commit()
    db_session.refresh(case)
    for person in people:
        db_session.refresh(person)
    db_session.add_all(
        [
            EntityRelationship(
                tenant_id=project.tenant_id,
                project_id=project.id,
                from_entity_id=case.id,
                to_entity_id=person.id,
                relationship_type="aaa_hidden" if person.archived_at else "zzz_visible",
                properties={},
            )
            for person in people
        ]
    )
    db_session.commit()

    res = admin_client.get(
        f"/api/ontology-workspaces/{workspace['id']}/runtime",
        params={"entity_type": "outreach_case"},
    )

    assert res.status_code == 200, res.text
    runtime_object = res.json()["objects"][0]
    assert len(runtime_object["related_entities"]) == 25
    assert runtime_object["related_entities_truncated"] is True


def test_ontology_workspace_runtime_filters_before_limit_and_orders_by_updated_at(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    workspace = _create_ontology_workspace(admin_client, project, name="Runtime order")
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
                name="maintenance_case",
                display_name="Maintenance Case",
                stratum=STRATUM_OPERATIONAL,
                operational_config={"states": ["new"]},
            ),
        ]
    )
    base_time = datetime(2026, 1, 1, tzinfo=timezone.utc)
    db_session.add_all(
        [
            Entity(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type="outreach_case",
                canonical_name="Older high-mention case",
                properties={},
                mention_count=50,
                created_at=base_time,
                updated_at=base_time,
            ),
            Entity(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type="outreach_case",
                canonical_name="Newest outreach case",
                properties={},
                mention_count=1,
                created_at=base_time + timedelta(minutes=1),
                updated_at=base_time + timedelta(minutes=1),
            ),
            Entity(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type="maintenance_case",
                canonical_name="Newest other case",
                properties={},
                mention_count=1,
                created_at=base_time + timedelta(minutes=2),
                updated_at=base_time + timedelta(minutes=2),
            ),
        ]
    )
    db_session.commit()

    res = admin_client.get(
        f"/api/ontology-workspaces/{workspace['id']}/runtime",
        params={"entity_type": "outreach_case", "limit": 1},
    )

    assert res.status_code == 200, res.text
    payload = res.json()
    assert payload["truncated"] is True
    assert [item["canonical_name"] for item in payload["objects"]] == ["Newest outreach case"]

    all_types_res = admin_client.get(
        f"/api/ontology-workspaces/{workspace['id']}/runtime",
        params={"limit": 1},
    )

    assert all_types_res.status_code == 200, all_types_res.text
    all_types_payload = all_types_res.json()
    assert all_types_payload["truncated"] is True
    assert [item["canonical_name"] for item in all_types_payload["objects"]] == [
        "Newest other case"
    ]


def test_ontology_workspace_runtime_excludes_test_scoped_related_entities(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    workspace = _create_ontology_workspace(admin_client, project, name="Runtime scope")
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
    case = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="outreach_case",
        canonical_name="Visible case",
        properties={},
    )
    visible_person = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Visible person",
        properties={},
    )
    rel_scoped_person = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Relationship-scoped person",
        properties={},
    )
    entity_scoped_person = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Entity-scoped person",
        properties={},
    )
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="runtime scoped neighbors",
        clock_at=utcnow(),
    )
    db_session.add_all([case, visible_person, rel_scoped_person, branch])
    db_session.commit()
    db_session.refresh(case)
    db_session.refresh(visible_person)
    db_session.refresh(rel_scoped_person)
    db_session.add(
        EntityRelationship(
            tenant_id=project.tenant_id,
            project_id=project.id,
            from_entity_id=case.id,
            to_entity_id=visible_person.id,
            relationship_type="assigned_to",
            properties={},
        )
    )
    db_session.commit()
    with project_branch_scope(branch.id):
        entity_scoped_person.project_branch_id = branch.id
        db_session.add(entity_scoped_person)
        db_session.flush()
        db_session.add_all(
            [
                EntityRelationship(
                    tenant_id=project.tenant_id,
                    project_id=project.id,
                    project_branch_id=branch.id,
                    from_entity_id=case.id,
                    to_entity_id=rel_scoped_person.id,
                    relationship_type="assigned_to",
                    properties={},
                ),
                EntityRelationship(
                    tenant_id=project.tenant_id,
                    project_id=project.id,
                    project_branch_id=branch.id,
                    from_entity_id=case.id,
                    to_entity_id=entity_scoped_person.id,
                    relationship_type="assigned_to",
                    properties={},
                ),
            ]
        )
        db_session.commit()

    res = admin_client.get(f"/api/ontology-workspaces/{workspace['id']}/runtime")

    assert res.status_code == 200, res.text
    payload = res.json()
    assert payload["objects"][0]["canonical_name"] == "Visible case"
    assert [item["canonical_name"] for item in payload["objects"][0]["related_entities"]] == [
        "Visible person"
    ]
