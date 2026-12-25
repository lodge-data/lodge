"""Reads by entity id follow merges and report deletions instead of failing bare (G1)."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.knowledge.entity_tombstones import EntityTombstone
from backend.models.projects.projects import Project
from backend.modules.ontology.entity_tombstones import TombstoneReason, tombstone_entities
from backend.tests.support.asset_sharing_api import member
from backend.tests.support.guest_access import define_dimension, restrict_entity
from backend.tests.support.merged_entities import make_entities, merge_into

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def _delete_row(db_session: Session, entity_id: uuid.UUID, successor_id: uuid.UUID | None = None):
    tombstone_entities(db_session, [entity_id], reason=TombstoneReason.BRANCH_PURGED)
    if successor_id is not None:
        db_session.execute(
            text("UPDATE entity_tombstones SET successor_id = :s WHERE entity_id = :e"),
            {"s": successor_id, "e": entity_id},
        )
    db_session.execute(text("DELETE FROM entities WHERE id = :id"), {"id": entity_id})
    db_session.commit()


def _get(client: TestClient, project: Project, entity_id: uuid.UUID):
    return client.get(f"/api/ontology/entities/{entity_id}", params={"project_id": str(project.id)})


def _batch(client: TestClient, project: Project, ids: list[uuid.UUID], **body: object):
    response = client.post(
        "/api/ontology/entities/batch",
        params={"project_id": str(project.id)},
        json={"entity_ids": [str(i) for i in ids], **body},
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_a_live_entity_reads_as_itself(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    (entity,) = make_entities(db_session, project, 1)
    db_session.commit()

    response = _get(admin_client, project, entity.id)

    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["id"], body["requested_id"], body["redirect"]) == (
        str(entity.id),
        str(entity.id),
        False,
    )
    assert body["project_id"] == str(project.id)


def test_a_merged_away_id_returns_the_survivor_with_the_requested_id(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    survivor, member_row = make_entities(db_session, project, 2)
    merge_into(db_session, project, survivor, member_row)

    response = _get(admin_client, project, member_row.id)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["id"] == str(survivor.id)
    assert body["requested_id"] == str(member_row.id)
    assert body["redirect"] is True
    # Without a project the redirect still resolves.
    unscoped = admin_client.get(f"/api/ontology/entities/{member_row.id}")
    assert unscoped.status_code == 200 and unscoped.json()["id"] == str(survivor.id)


def test_a_deleted_id_answers_410_with_its_tombstone(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    gone, successor = make_entities(db_session, project, 2)
    db_session.commit()
    gone_id = gone.id
    _delete_row(db_session, gone_id, successor.id)

    response = _get(admin_client, project, gone_id)

    assert response.status_code == 410, response.text
    detail = response.json()["detail"]
    assert detail["requested_id"] == str(gone_id)
    assert detail["reason"] == "branch_purged"
    assert detail["successor_id"] == str(successor.id)
    assert detail["deleted_at"]
    unscoped = admin_client.get(f"/api/ontology/entities/{gone_id}")
    assert unscoped.status_code == 410


def test_an_unknown_id_is_a_plain_404(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    assert _get(admin_client, project, uuid.uuid4()).status_code == 404
    assert admin_client.get(f"/api/ontology/entities/{uuid.uuid4()}").status_code == 404


def test_a_tombstone_needs_read_on_its_project(
    user_client: TestClient, db_session: Session, project: Project, normal_user: User
) -> None:
    (gone,) = make_entities(db_session, project, 1)
    db_session.commit()
    gone_id = gone.id
    _delete_row(db_session, gone_id)

    outsider = _get(user_client, project, gone_id)
    assert outsider.status_code == 404
    assert user_client.get(f"/api/ontology/entities/{gone_id}").status_code == 404

    member(db_session, project, normal_user)
    reader = _get(user_client, project, gone_id)
    assert reader.status_code == 410


def test_a_tombstone_does_not_name_a_successor_the_caller_cannot_read(
    user_client: TestClient, db_session: Session, project: Project, normal_user: User
) -> None:
    gone, secret = make_entities(db_session, project, 2)
    db_session.commit()
    gone_id = gone.id
    _delete_row(db_session, gone_id, secret.id)
    defined = define_dimension(db_session, project, "clearance", ["secret"])
    restrict_entity(db_session, defined, secret.id, "secret")
    member(db_session, project, normal_user)

    response = _get(user_client, project, gone_id)

    assert response.status_code == 410, response.text
    assert response.json()["detail"]["successor_id"] is None
    assert response.json()["detail"]["reason"] == "branch_purged"


def test_a_redirect_never_reveals_a_survivor_the_caller_cannot_read(
    user_client: TestClient, db_session: Session, project: Project, normal_user: User
) -> None:
    survivor, open_member, hidden_member = make_entities(db_session, project, 3)
    merge_into(db_session, project, survivor, open_member, hidden_member)
    survivor_id, open_id, hidden_id = survivor.id, open_member.id, hidden_member.id
    defined = define_dimension(db_session, project, "clearance", ["secret"])
    restrict_entity(db_session, defined, survivor_id, "secret")
    restrict_entity(db_session, defined, hidden_id, "secret")
    member(db_session, project, normal_user)

    # The survivor is hidden, so even the readable member does not point at it.
    assert _get(user_client, project, open_id).status_code == 404
    # A hidden member is not found, however its membership points.
    assert _get(user_client, project, hidden_id).status_code == 404
    assert _get(user_client, project, survivor_id).status_code == 404

    batch = _batch(
        user_client,
        project,
        [open_id, hidden_id, survivor_id],
        include_all=True,
    )
    assert [(ref["requested_id"], ref["status"]) for ref in batch["refs"]] == [
        (str(open_id), "not_found"),
        (str(hidden_id), "not_found"),
        (str(survivor_id), "not_found"),
    ]
    assert batch["items"] == []


def test_the_batch_answers_every_requested_id(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    survivor, member_row, deleted, successor, live = make_entities(db_session, project, 5)
    merge_into(db_session, project, survivor, member_row)
    deleted_id = deleted.id
    _delete_row(db_session, deleted_id, successor.id)
    unknown = uuid.uuid4()

    batch = _batch(
        admin_client, project, [live.id, member_row.id, deleted_id, unknown, survivor.id, live.id]
    )

    assert batch["refs"] == [
        {"requested_id": str(live.id), "status": "live", "entity_id": str(live.id)},
        {"requested_id": str(member_row.id), "status": "redirect", "entity_id": str(survivor.id)},
        {
            "requested_id": str(deleted_id),
            "status": "tombstone",
            "reason": "branch_purged",
            "successor_id": str(successor.id),
            "deleted_at": batch["refs"][2]["deleted_at"],
        },
        {"requested_id": str(unknown), "status": "not_found"},
        {"requested_id": str(survivor.id), "status": "live", "entity_id": str(survivor.id)},
    ]
    assert batch["refs"][2]["deleted_at"]
    assert [row["id"] for row in batch["items"]] == [str(live.id), str(survivor.id)]


def test_a_merged_member_is_redirected_even_when_archived_rows_are_requested(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    survivor, member_row = make_entities(db_session, project, 2)
    merge_into(db_session, project, survivor, member_row)

    batch = _batch(admin_client, project, [member_row.id], include_all=True)

    assert [(ref["status"], ref["entity_id"]) for ref in batch["refs"]] == [
        ("redirect", str(survivor.id))
    ]
    # The merged-away row is hidden from listings even when archived rows are
    # requested, so the survivor's row is the one that answers.
    assert [row["id"] for row in batch["items"]] == [str(survivor.id)]


def test_removing_an_entity_archives_it_and_writes_no_tombstone(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    (entity,) = make_entities(db_session, project, 1)
    db_session.commit()

    removed = admin_client.delete(
        f"/api/ontology/entities/{entity.id}", params={"project_id": str(project.id)}
    )

    assert removed.status_code == 204, removed.text
    assert db_session.get(EntityTombstone, entity.id) is None
    assert _get(admin_client, project, entity.id).status_code == 200
