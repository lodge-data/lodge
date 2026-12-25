"""Public delete operations for ontology records: what they remove, who may, and the audit.

The branch half (a Main record removed from a branch stays on Main) runs in the
shared harness, ``test_branch_main_record_writes``. These tests pin Main
behavior, the authorization of each route through an API key, the
single-entry delete of a dated property value, and a branch edge that was
forked before it was deleted.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.core.ontology.branch_scope import selected_branch_scope, visible_scoped_row_or_none
from backend.models.access.users import User
from backend.models.audit.logs import AuditLog
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_timeseries_observations import EntityTimeSeriesObservation
from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition
from backend.models.knowledge.operational_rules import OperationalRule
from backend.models.project_branches import ProjectBranchChange
from backend.models.projects.projects import Project
from backend.modules.api_keys.service import issue_api_key
from backend.modules.permissions.members import add_member
from backend.tests.support.branch_main_writes import main_entity, new_branch
from backend.tests.support.branch_main_writes_ontology import _seed_edge
from backend.tests.support.branch_main_writes_operations import _seed_operations

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def _key(session: Session, owner: User, project: Project, scopes: list[str]) -> dict[str, str]:
    issued = issue_api_key(
        session,
        name=f"agent-{uuid.uuid4().hex[:8]}",
        created_by=owner.id,
        user_id=owner.id,
        tenant_id=owner.tenant_id,
        project_ids=[project.id],
        scopes=scopes,
    )
    session.commit()
    return {"Authorization": f"Bearer {issued.plaintext}"}


def _audit(session: Session, event_type: str, target_id: object) -> AuditLog:
    session.expire_all()
    row = session.exec(
        select(AuditLog)
        .where(AuditLog.event_type == event_type)
        .where(AuditLog.target_id == str(target_id))
    ).first()
    assert row is not None, f"no {event_type} audit event for {target_id}"
    return row


def _observe(client: TestClient, headers, project: Project, entity_id, valid_from: str, value: str):
    response = client.post(
        f"/api/ontology/entities/{entity_id}/timeseries/location/observations",
        json={
            "project_id": str(project.id),
            "observations": [
                {
                    "observed_at": "2026-10-01T00:00:00Z",
                    "valid_from": valid_from,
                    "value": value,
                    "value_type": "string",
                    "evidence": "Profile states this residence.",
                }
            ],
        },
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()["observations"][0]["observation_id"]


def test_entity_delete_archives_and_restore_brings_it_back(
    client: TestClient, db_session: Session, admin_user: User, project: Project
) -> None:
    entity = main_entity(db_session, project, name="Wrong Person")
    headers = _key(db_session, admin_user, project, ["read:entities", "write:entities"])
    url = f"/api/ontology/entities/{entity.id}?project_id={project.id}"

    assert client.delete(url, headers=headers).status_code == 204
    db_session.expire_all()
    assert db_session.get(Entity, entity.id).archived_at is not None
    assert client.delete(url, headers=headers).status_code == 204  # idempotent
    _audit(db_session, "ontology.entity.archive", entity.id)

    restore = f"/api/ontology/entities/{entity.id}/restore?project_id={project.id}"
    assert client.post(restore, headers=headers).status_code == 204
    db_session.expire_all()
    assert db_session.get(Entity, entity.id).archived_at is None

    other_project = client.delete(
        f"/api/ontology/entities/{entity.id}?project_id={uuid.uuid4()}", headers=headers
    )
    assert other_project.status_code in (403, 404)


def test_deletes_need_the_write_scope_and_a_role_that_writes(
    client: TestClient,
    db_session: Session,
    admin_user: User,
    normal_user: User,
    project: Project,
) -> None:
    context = _seed_edge(db_session, project, admin_user)
    read_only = _key(db_session, admin_user, project, ["read:entities"])
    refused = client.delete(
        f"/api/ontology/relationships/{context['edge'].id}?project_id={project.id}",
        headers=read_only,
    )
    assert refused.status_code == 403
    assert "write:entities" in refused.text

    add_member(db_session, project_id=project.id, user_id=normal_user.id, role="viewer")
    db_session.commit()
    viewer = _key(db_session, normal_user, project, ["read:entities", "write:entities"])
    for method, url in (
        ("DELETE", f"/api/ontology/relationships/{context['edge'].id}?project_id={project.id}"),
        ("DELETE", f"/api/ontology/entities/{context['left'].id}?project_id={project.id}"),
    ):
        response = client.request(method, url, headers=viewer)
        assert response.status_code in (403, 404), response.text
    db_session.expire_all()
    assert db_session.get(EntityRelationship, context["edge"].id) is not None
    assert db_session.get(Entity, context["left"].id).archived_at is None


def test_relationship_delete_on_main_removes_the_edge_and_audits_it_whole(
    client: TestClient, db_session: Session, admin_user: User, project: Project
) -> None:
    context = _seed_edge(db_session, project, admin_user)
    edge_id = context["edge"].id
    headers = _key(db_session, admin_user, project, ["read:entities", "write:entities"])
    url = f"/api/ontology/relationships/{edge_id}?project_id={project.id}"

    assert client.delete(url, headers=headers).status_code == 204
    db_session.expire_all()
    assert db_session.get(EntityRelationship, edge_id) is None
    snapshot = _audit(db_session, "ontology.relationship.delete", edge_id).details["relationship"]
    assert snapshot["relationship_type"] == "knows"
    assert snapshot["valid_from"].startswith("2020-01-01")
    assert client.delete(url, headers=headers).status_code == 404


def test_a_branch_can_delete_an_edge_it_already_forked(
    client: TestClient, db_session: Session, admin_user: User, project: Project
) -> None:
    context = _seed_edge(db_session, project, admin_user)
    edge_id = context["edge"].id
    branch = new_branch(db_session, project)
    headers = {
        **_key(db_session, admin_user, project, ["read:entities", "write:entities"]),
        "X-Lodge-Branch-Id": str(branch.id),
    }
    forked = client.patch(
        f"/api/ontology/relationships/{edge_id}/valid-interval",
        json={"project_id": str(project.id), "valid_from": "2021-01-01", "valid_to": None},
        headers=headers,
    )
    assert forked.status_code == 200, forked.text

    deleted = client.delete(
        f"/api/ontology/relationships/{edge_id}?project_id={project.id}", headers=headers
    )
    assert deleted.status_code == 204, deleted.text
    db_session.expire_all()
    changes = db_session.exec(
        select(ProjectBranchChange)
        .where(ProjectBranchChange.branch_id == branch.id)
        .where(ProjectBranchChange.logical_resource_id == edge_id)
        .execution_options(include_all_project_branches=True)
    ).all()
    assert [change.change_type for change in changes] == ["deleted"]
    with selected_branch_scope(branch.id):
        assert visible_scoped_row_or_none(db_session, EntityRelationship, edge_id) is None
    main = db_session.get(EntityRelationship, edge_id)
    assert main is not None and main.valid_from == datetime(2020, 1, 1, tzinfo=timezone.utc)
    reread = client.get(f"/api/ontology/relationships/{edge_id}", headers=headers)
    assert reread.status_code == 404


def test_one_dated_property_entry_can_be_found_and_deleted(
    client: TestClient, db_session: Session, admin_user: User, project: Project
) -> None:
    entity = main_entity(db_session, project, name="Ada Moves")
    headers = _key(db_session, admin_user, project, ["read:entities", "write:entities"])
    wrong = _observe(client, headers, project, entity.id, "2022-08-01T00:00:00Z", "Austin")
    right = _observe(client, headers, project, entity.id, "2024-01-01T00:00:00Z", "Dallas")

    series = client.get(
        f"/api/ontology/entities/{entity.id}/timeseries/location",
        params={
            "granularity": "raw",
            "start": "2021-01-01T00:00:00Z",
            "end": "2030-01-01T00:00:00Z",
        },
        headers=headers,
    )
    assert series.status_code == 200, series.text
    assert {point["observation_id"] for point in series.json()["points"]} == {wrong, right}

    base = f"/api/ontology/entities/{entity.id}/timeseries/location/observations"
    deleted = client.delete(f"{base}/{wrong}?project_id={project.id}", headers=headers)
    assert deleted.status_code == 204, deleted.text
    db_session.expire_all()
    assert db_session.get(EntityTimeSeriesObservation, uuid.UUID(wrong)) is None
    assert db_session.get(EntityTimeSeriesObservation, uuid.UUID(right)) is not None
    audit = _audit(db_session, "ontology.entity_timeseries.observation_deleted", entity.id)
    assert audit.details["observation"]["value"] == "Austin"

    again = client.delete(f"{base}/{wrong}?project_id={project.id}", headers=headers)
    assert again.status_code == 404
    other = main_entity(db_session, project, name="Someone Else")
    misattributed = client.delete(
        f"/api/ontology/entities/{other.id}/timeseries/location/observations/{right}"
        f"?project_id={project.id}",
        headers=headers,
    )
    assert misattributed.status_code == 404


def test_a_branch_deletes_its_own_entry_and_refuses_mains(
    client: TestClient, db_session: Session, admin_user: User, project: Project
) -> None:
    entity = main_entity(db_session, project, name="Ada Branch")
    key = _key(db_session, admin_user, project, ["read:entities", "write:entities"])
    main_entry = _observe(client, key, project, entity.id, "2022-08-01T00:00:00Z", "Austin")
    branch = new_branch(db_session, project)
    on_branch = {**key, "X-Lodge-Branch-Id": str(branch.id)}
    branch_entry = _observe(client, on_branch, project, entity.id, "2023-03-01T00:00:00Z", "Waco")

    base = f"/api/ontology/entities/{entity.id}/timeseries/location/observations"
    refused = client.delete(f"{base}/{main_entry}?project_id={project.id}", headers=on_branch)
    assert refused.status_code == 409
    assert "Main" in refused.json()["detail"]
    removed = client.delete(f"{base}/{branch_entry}?project_id={project.id}", headers=on_branch)
    assert removed.status_code == 204, removed.text
    db_session.expire_all()
    assert db_session.get(EntityTimeSeriesObservation, uuid.UUID(branch_entry)) is None
    main_row = db_session.get(EntityTimeSeriesObservation, uuid.UUID(main_entry))
    assert main_row is not None and main_row.project_branch_id is None


def test_operation_type_delete_refuses_while_a_rule_proposes_it(
    client: TestClient, db_session: Session, admin_user: User, project: Project
) -> None:
    context = _seed_operations(db_session, project, admin_user)
    headers = _key(db_session, admin_user, project, ["read:entities", "write:entities"])
    type_url = f"/api/ontology/operation-types/{context['operation_type'].id}"

    blocked = client.delete(type_url, headers=headers)
    assert blocked.status_code == 409
    assert "Review new churches" in blocked.json()["detail"]

    rule_url = f"/api/ontology/operational-rules/{context['rule'].id}"
    assert client.delete(rule_url, headers=headers).status_code == 204
    assert client.delete(type_url, headers=headers).status_code == 204
    db_session.expire_all()
    rule = db_session.get(OperationalRule, context["rule"].id)
    assert rule.archived_at is not None and rule.enabled is False
    archived = db_session.get(OntologyOperationTypeDefinition, context["operation_type"].id)
    assert archived.status == "archived"
    listed = client.get(
        "/api/ontology/operation-types", params={"project_id": str(project.id)}, headers=headers
    )
    assert str(archived.id) not in {row["id"] for row in listed.json()}

    proposed = client.post(
        "/api/ontology/operation-runs",
        json={
            "project_id": str(project.id),
            "operation_type_id": str(archived.id),
            "target_entity_id": str(context["targets"][1].id),
            "parameters": {},
        },
        headers=headers,
    )
    assert proposed.status_code in (404, 409, 422), proposed.text
