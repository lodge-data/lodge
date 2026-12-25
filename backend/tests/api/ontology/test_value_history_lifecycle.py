"""The value menu's History across a record's life: removal and restore, a hard
delete, a branch's working copy, links between records, and a published app's
viewer.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.ontology.registry.core import create_entity
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.ontology.entity_tombstones import TombstoneReason, tombstone_entities
from backend.modules.ontology.projection.contract import start_projection_run
from backend.tests.api.access.test_public_app_guests import (
    _guest_link_app,
    _invite,
    _Mailbox,
    _sign_in,
)
from backend.tests.api.access.test_public_app_guests import mailbox as mailbox
from backend.tests.support.database_fixtures import DEFAULT_TEST_TENANT_ID
from backend.tests.support.guest_access import define_dimension, restrict_entity

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def _person(session: Session, project: Project, name: str, **properties: object) -> Entity:
    """A person recorded on Main by a projection run."""

    _run, envelope = start_projection_run(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.DATATABLE,
        source_asset_id=project.id,
        source_locator={"row_key": name, "identity": {"id": name}},
        trigger_kind="api_test",
        projector_id="api_entity_projector",
        write_scope=f"api:{project.id}:{name}",
        stage_statuses={"entity_projection": {"status": "running"}},
    )
    entity = create_entity(
        session, project.id, "person", name, dict(properties), projection_envelope=envelope
    )
    session.commit()
    session.refresh(entity)
    return entity


def _branch(session: Session, project: Project) -> ProjectBranch:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"history-{uuid.uuid4().hex[:8]}",
        clock_at=datetime.now(UTC),
    )
    session.add(branch)
    session.commit()
    session.refresh(branch)
    return branch


def _edit(client: TestClient, entity_id: uuid.UUID, name: str, value: str, **headers: str):
    response = client.patch(
        f"/api/ontology/entities/{entity_id}/profile",
        json={"properties": {name: value}, "corrects": [name]},
        headers=headers,
    )
    assert response.status_code == 200, response.text


def _history(client: TestClient, entity_id: uuid.UUID, **params: str):
    headers = {"X-Lodge-Branch-Id": params.pop("branch")} if "branch" in params else {}
    return client.get(f"/api/ontology/entities/{entity_id}/history", params=params, headers=headers)


def _kinds(body: dict) -> list[str]:
    return [event["kind"] for event in body["events"]]


def test_removing_and_restoring_a_record_shows_in_its_history_and_in_a_count(
    admin_client: TestClient, db_session: Session, admin_user: User, project: Project
) -> None:
    kept = _person(db_session, project, "Ada Kept")
    moved = _person(db_session, project, "Ben Moved")
    query = {"project_id": str(project.id)}

    removed = admin_client.delete(f"/api/ontology/entities/{moved.id}", params=query)
    restored = admin_client.post(f"/api/ontology/entities/{moved.id}/restore", params=query)
    assert (removed.status_code, restored.status_code) == (204, 204)

    record = _history(admin_client, moved.id)
    assert record.status_code == 200, record.text
    events = record.json()["events"]
    assert _kinds(record.json())[:2] == ["restored", "removed"]
    assert {event["cause"]["by"]["id"] for event in events[:2]} == {str(admin_user.id)}

    counted = admin_client.post(
        "/api/ontology/value-history/records", json={"entity_ids": [str(kept.id)]}
    )
    assert counted.status_code == 200, counted.text
    body = counted.json()
    assert body["count_now"] == 2
    newest, middle = body["batches"][0], body["batches"][1]
    assert newest["cause"]["kind"] == "restored"
    assert (newest["entered_count"], newest["count_before"], newest["count_after"]) == (1, 1, 2)
    assert middle["cause"]["kind"] == "removed"
    assert (middle["left_count"], middle["count_before"], middle["count_after"]) == (1, 2, 1)
    assert middle["left"][0]["id"] == str(moved.id)


def test_a_record_still_removed_counts_as_left_and_keeps_its_history(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    kept = _person(db_session, project, "Ada Kept")
    gone = _person(db_session, project, "Cal Gone")
    admin_client.delete(f"/api/ontology/entities/{gone.id}", params={"project_id": str(project.id)})

    record = _history(admin_client, gone.id)
    counted = admin_client.post(
        "/api/ontology/value-history/records", json={"entity_ids": [str(kept.id)]}
    )

    assert record.status_code == 200, record.text
    assert _kinds(record.json())[0] == "removed"
    assert counted.json()["count_now"] == 1
    assert counted.json()["batches"][0]["left"][0] == {
        "id": str(gone.id),
        "name": "Cal Gone",
        "counted_now": False,
    }


def test_a_hard_deleted_record_answers_gone_with_no_history(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    deleted = _person(db_session, project, "Dee Deleted", family_name="Sentinel-Deleted")
    tombstone_entities(db_session, [deleted.id], reason=TombstoneReason.DELETED_BY_BRANCH_MERGE)
    db_session.delete(deleted)
    db_session.commit()

    response = _history(admin_client, deleted.id, property_name="family_name")

    assert response.status_code == 410
    assert "Sentinel-Deleted" not in response.text


def test_a_branch_shows_what_its_record_inherited_from_main_and_nothing_main_did_after(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    person = _person(db_session, project, "Elsa Shelby", family_name="Shelby", middle_name="C.")
    _edit(admin_client, person.id, "middle_name", "Claire")
    branch = _branch(db_session, project)
    on_branch = str(branch.id)
    _edit(admin_client, person.id, "family_name", "Shaffer", **{"X-Lodge-Branch-Id": on_branch})
    _edit(admin_client, person.id, "family_name", "Schafer")

    branch_name = _history(
        admin_client, person.id, property_name="family_name", branch=on_branch
    ).json()
    main_name = _history(admin_client, person.id, property_name="family_name").json()
    branch_middle = _history(
        admin_client, person.id, property_name="middle_name", branch=on_branch
    ).json()
    branch_record = _history(admin_client, person.id, branch=on_branch).json()

    edits = [event for event in branch_name["events"] if event["kind"] == "manual_edit"]
    assert [event["value"] for event in edits] == ["Shaffer"]
    assert branch_name["current"]["value"] == "Shaffer"
    assert [event["value"] for event in main_name["events"] if event["kind"] == "manual_edit"] == [
        "Schafer"
    ]
    assert "Shaffer" not in str(main_name["events"])
    # Main's edit before the fork is the branch's history too.
    assert [
        event["value"] for event in branch_middle["events"] if event["kind"] == "manual_edit"
    ] == ["Claire"]
    # The working copy began when Main's record did, not at the fork.
    [created] = [event for event in branch_record["events"] if event["kind"] == "created"]
    assert datetime.fromisoformat(created["at"]) <= datetime.fromisoformat(
        str(person.created_at.replace(tzinfo=UTC).isoformat())
    )

    counted = admin_client.post(
        "/api/ontology/value-history/records",
        json={"entity_ids": [str(person.id)]},
        headers={"X-Lodge-Branch-Id": on_branch},
    )
    assert counted.status_code == 200, counted.text
    body = counted.json()
    assert body["count_now"] == 1
    assert [(batch["entered_count"], batch["left_count"]) for batch in body["batches"]] == [(1, 0)]


def _link(session: Session, project: Project) -> EntityRelationship:
    left = _person(session, project, "Fay Left")
    right = _person(session, project, "Gus Right")
    link = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=left.id,
        to_entity_id=right.id,
        relationship_type="knows",
    )
    session.add(link)
    session.commit()
    return link


def test_a_relationship_history_shows_its_creation(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    link = _link(db_session, project)

    response = admin_client.get(f"/api/ontology/relationships/{link.id}/history")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["target"] == {
        "kind": "relationship",
        "id": str(link.id),
        "property": None,
        "name": "knows",
    }
    assert _kinds(body) == ["created"]


def test_a_reader_outside_the_project_gets_no_relationship_history(
    user_client: TestClient, db_session: Session, project: Project
) -> None:
    link = _link(db_session, project)

    outsider = user_client.get(f"/api/ontology/relationships/{link.id}/history")

    assert outsider.status_code in {403, 404}
    assert "knows" not in outsider.text


@pytest.fixture
def _apps_tenant(publisher: TestClient) -> None:
    publisher.headers["X-Tenant-Id"] = str(DEFAULT_TEST_TENANT_ID)


@pytest.mark.usefixtures("_apps_tenant")
def test_a_published_apps_guest_sees_what_changed_but_never_who_or_a_withheld_record(
    publisher: TestClient,
    visitor: TestClient,
    mailbox: _Mailbox,
    db_session: Session,
    admin_user: User,
    project: Project,
) -> None:
    shown = _person(db_session, project, "Hal Shown", family_name="Old")
    hidden = _person(db_session, project, "Ivy Hidden", family_name="Sentinel-Hidden")
    shown_id, hidden_id = shown.id, hidden.id
    _edit(publisher, shown_id, "family_name", "New")
    keys = define_dimension(db_session, project, "office", ["staff"])
    restrict_entity(db_session, keys, hidden_id, "staff")
    db_session.commit()
    workspace, link = _guest_link_app(publisher, project, db_session)
    _invite(publisher, workspace, "guest@example.com")
    headers = _sign_in(visitor, mailbox, link, "guest@example.com")

    response = visitor.get(
        f"/api/public-apps/{link}/value-history",
        params={"entity_id": str(shown_id), "property_name": "family_name"},
        headers=headers,
    )
    withheld = visitor.get(
        f"/api/public-apps/{link}/value-history",
        params={"entity_id": str(hidden_id), "property_name": "family_name"},
        headers=headers,
    )

    assert response.status_code == 200, response.text
    assert response.headers["Cache-Control"] == "private, no-store"
    [edit] = [event for event in response.json()["events"] if event["kind"] == "manual_edit"]
    assert edit["value"] == "New"
    assert edit["cause"]["by"] == {"id": None, "name": None}
    assert str(admin_user.id) not in response.text and admin_user.email not in response.text
    assert withheld.status_code == 404
    assert "Sentinel-Hidden" not in withheld.text
