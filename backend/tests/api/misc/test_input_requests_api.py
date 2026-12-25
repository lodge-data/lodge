"""Decision card routes: create, read, answer, dismiss, and who may do each."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, col, select

from backend.models.access.users import User
from backend.models.agent_input_requests import AgentInputRequest
from backend.models.communications.notifications import Notification
from backend.models.events.domain_events import DomainEvent
from backend.models.projects.projects import Project
from backend.modules.permissions import add_member
from backend.tests.conftest import _create_user, _token_for
from backend.tests.contracts.access.project_key_helpers import issue_key

pytestmark = pytest.mark.integration

CHOOSE = {
    "kind": "choose",
    "title": "Which sheet holds the orders?",
    "body": "I found two sheets with order-like columns.",
    "options": [
        {"value": "orders_2026", "label": "Orders 2026"},
        {"value": "orders_archive", "label": "Orders archive", "description": "Older rows"},
    ],
    "default_value": "orders_2026",
}


def _bearer(user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer {_token_for(user)}"}


def _member(db_session: Session, project: Project, email: str, role: str) -> User:
    user = _create_user(db_session, email=email)
    add_member(db_session, project_id=project.id, user_id=user.id, role=role)
    db_session.commit()
    return user


def _create(client: TestClient, project: Project, body: dict, headers=None) -> dict:
    response = client.post(
        f"/api/projects/{project.id}/input-requests", json=body, headers=headers or {}
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_create_list_get_round_trip(
    admin_client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    long_body = "x" * 15_000
    card = _create(admin_client, project, {**CHOOSE, "body": long_body})
    assert card["status"] == "pending"
    assert card["requested_via"] == "session"
    assert card["requested_by_user_id"] == str(admin_user.id)
    assert card["body"] == long_body  # full value, never cut short
    assert card["options"][1]["description"] == "Older rows"

    listed = admin_client.get(f"/api/projects/{project.id}/input-requests?status=pending").json()
    assert [row["id"] for row in listed] == [card["id"]]
    assert (
        admin_client.get(f"/api/projects/{project.id}/input-requests?status=answered").json() == []
    )
    fetched = admin_client.get(f"/api/projects/{project.id}/input-requests/{card['id']}")
    assert fetched.json()["title"] == CHOOSE["title"]

    event = db_session.exec(
        select(DomainEvent).where(col(DomainEvent.verb) == "agent.input_requested")
    ).one()
    assert event.payload["request_id"] == card["id"]
    assert event.project_id == project.id
    # The project owner manages the engagement, so the owner is told.
    notification = db_session.exec(
        select(Notification).where(col(Notification.event_id) == event.id)
    ).one()
    assert notification.user_id == admin_user.id
    assert notification.payload["request_id"] == card["id"]
    assert notification.read_at is None


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ({**CHOOSE, "options": CHOOSE["options"][:1]}, "at least two options"),
        ({**CHOOSE, "default_value": "missing"}, "default_value"),
        ({"kind": "confirm", "title": "Ok?", "options": CHOOSE["options"]}, "only allowed"),
        ({"kind": "connect", "title": "Connect Drive"}, "kind"),
        (
            {
                "kind": "connect",
                "title": "Connect Drive",
                "connector_type": "google_drive",
                "payload": {"require_background": "yes"},
            },
            "kind",
        ),
        (
            {"kind": "free_text", "title": "Why?", "connector_type": "google_drive"},
            "connector_type",
        ),
        ({"kind": "free_text", "title": "   "}, "blank"),
        ({"kind": "free_text", "title": "Why?", "payload": {"blob": "y" * 70_000}}, "payload"),
        ({"kind": "invite", "title": "Invite", "default_value": "a@b.co"}, "payload instead"),
    ],
)
def test_create_validation(
    admin_client: TestClient, project: Project, body: dict, message: str
) -> None:
    response = admin_client.post(f"/api/projects/{project.id}/input-requests", json=body)
    assert response.status_code == 422
    assert message in response.text


def test_connect_card_creation_is_retired(
    admin_client: TestClient, project: Project
) -> None:
    response = admin_client.post(
        f"/api/projects/{project.id}/input-requests",
        json={"kind": "connect", "title": "Connect", "connector_type": "not_a_connector"},
    )
    assert response.status_code == 422
    assert "kind" in response.text


def test_answer_marks_card_answered_publishes_and_reads_notifications(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    card = _create(admin_client, project, CHOOSE)
    response = admin_client.post(
        f"/api/projects/{project.id}/input-requests/{card['id']}/answer",
        json={"answer": "orders_archive"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "answered"
    assert body["answer"] == "orders_archive"
    assert body["answered_at"] is not None

    event = db_session.exec(
        select(DomainEvent).where(col(DomainEvent.verb) == "agent.input_answered")
    ).one()
    assert event.asset_kind == "agent_input_request"
    assert str(event.asset_id) == card["id"]
    assert event.payload["answer"] == "orders_archive"
    db_session.expire_all()
    unread = db_session.exec(
        select(Notification).where(
            col(Notification.verb) == "agent.input_requested",
            col(Notification.read_at).is_(None),
        )
    ).all()
    assert unread == []

    again = admin_client.post(
        f"/api/projects/{project.id}/input-requests/{card['id']}/answer",
        json={"answer": "orders_2026"},
    )
    assert again.status_code == 409


@pytest.mark.parametrize(
    ("card", "bad", "good"),
    [
        ({"kind": "confirm", "title": "Mapping right?"}, "yes", True),
        ({"kind": "free_text", "title": "What is a lead?"}, "  ", "A lead is a contact"),
        (CHOOSE, "orders", "orders_2026"),
    ],
)
def test_answer_shape_is_validated_per_kind(
    admin_client: TestClient, project: Project, card: dict, bad, good
) -> None:
    created = _create(admin_client, project, card)
    path = f"/api/projects/{project.id}/input-requests/{created['id']}/answer"
    assert admin_client.post(path, json={"answer": bad}).status_code == 422
    response = admin_client.post(path, json={"answer": good})
    assert response.status_code == 200, response.text
    assert response.json()["answer"] == good


def test_invite_answer_requires_a_real_member(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    card = _create(admin_client, project, {"kind": "invite", "title": "Add your analyst"})
    path = f"/api/projects/{project.id}/input-requests/{card['id']}/answer"
    missing = admin_client.post(path, json={"answer": {"email": "new@x.test", "role": "member"}})
    assert missing.status_code == 422
    assert "not a member" in missing.text
    _member(db_session, project, "new@x.test", "viewer")
    bad_role = admin_client.post(path, json={"answer": {"email": "new@x.test", "role": "owner"}})
    assert bad_role.status_code == 422
    ok = admin_client.post(path, json={"answer": {"email": "NEW@x.test", "role": "member"}})
    assert ok.status_code == 200, ok.text
    assert ok.json()["answer"] == {"email": "new@x.test", "role": "member"}


def test_dismiss_closes_the_card(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    card = _create(admin_client, project, CHOOSE)
    response = admin_client.post(f"/api/projects/{project.id}/input-requests/{card['id']}/dismiss")
    assert response.status_code == 200
    assert response.json()["status"] == "dismissed"
    assert db_session.exec(
        select(DomainEvent).where(col(DomainEvent.verb) == "agent.input_dismissed")
    ).one()
    answer = admin_client.post(
        f"/api/projects/{project.id}/input-requests/{card['id']}/answer",
        json={"answer": "orders_2026"},
    )
    assert answer.status_code == 409


def test_who_may_answer(client: TestClient, db_session: Session, project: Project) -> None:
    asker = _member(db_session, project, "asker@x.test", "editor")
    bystander = _member(db_session, project, "bystander@x.test", "editor")
    viewer = _member(db_session, project, "viewer-only@x.test", "viewer")
    outsider = _create_user(db_session, email="outsider@x.test")
    card = _create(client, project, CHOOSE, headers=_bearer(asker))
    # A viewer reads cards but cannot post one: posting is an agent write.
    viewer_post = client.post(
        f"/api/projects/{project.id}/input-requests", json=CHOOSE, headers=_bearer(viewer)
    )
    assert viewer_post.status_code == 404
    viewer_read = client.get(
        f"/api/projects/{project.id}/input-requests/{card['id']}", headers=_bearer(viewer)
    )
    assert viewer_read.status_code == 200
    path = f"/api/projects/{project.id}/input-requests/{card['id']}/answer"

    outsider_read = client.get(
        f"/api/projects/{project.id}/input-requests/{card['id']}", headers=_bearer(outsider)
    )
    assert outsider_read.status_code == 404
    refused = client.post(path, json={"answer": "orders_2026"}, headers=_bearer(bystander))
    assert refused.status_code == 403
    allowed = client.post(path, json={"answer": "orders_2026"}, headers=_bearer(asker))
    assert allowed.status_code == 200, allowed.text
    assert allowed.json()["answered_by_user_id"] == str(asker.id)


def test_viewer_cannot_set_the_goal_but_can_read_setup(
    client: TestClient, db_session: Session, project: Project
) -> None:
    viewer = _member(db_session, project, "viewer@x.test", "viewer")
    assert (
        client.get(f"/api/projects/{project.id}/setup", headers=_bearer(viewer)).status_code == 200
    )
    response = client.put(
        f"/api/projects/{project.id}/setup/goal",
        json={"goal": "Track orders"},
        headers=_bearer(viewer),
    )
    assert response.status_code == 404


def test_cards_are_isolated_by_project(
    admin_client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    other = Project(tenant_id=uuid.uuid4(), name="Other tenant project", owner_id=admin_user.id)
    db_session.add(other)
    db_session.commit()
    card = _create(admin_client, other, CHOOSE)
    response = admin_client.get(f"/api/projects/{project.id}/input-requests/{card['id']}")
    assert response.status_code == 404
    answer = admin_client.post(
        f"/api/projects/{project.id}/input-requests/{card['id']}/answer",
        json={"answer": "orders_2026"},
    )
    assert answer.status_code == 404
    assert admin_client.get(f"/api/projects/{project.id}/input-requests").json() == []


def test_api_key_can_ask_and_read_but_never_answer(
    client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    token = issue_key(
        db_session,
        admin_user,
        [project.id],
        ["read:input_requests", "write:input_requests"],
    )
    headers = {"Authorization": f"Bearer {token}"}
    card = _create(client, project, CHOOSE, headers=headers)
    assert card["requested_via"] == "api_key"
    row = db_session.get(AgentInputRequest, uuid.UUID(card["id"]))
    assert row is not None and row.requested_by_api_key_id is not None
    listed = client.get(f"/api/projects/{project.id}/input-requests", headers=headers)
    assert listed.status_code == 200
    for action, body in (("answer", {"answer": "orders_2026"}), ("dismiss", None)):
        response = client.post(
            f"/api/projects/{project.id}/input-requests/{card['id']}/{action}",
            json=body,
            headers=headers,
        )
        assert response.status_code == 403, response.text


def test_api_key_needs_the_input_request_scopes(
    client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    token = issue_key(db_session, admin_user, [project.id], ["read:input_requests"])
    headers = {"Authorization": f"Bearer {token}"}
    refused = client.post(
        f"/api/projects/{project.id}/input-requests", json=CHOOSE, headers=headers
    )
    assert refused.status_code == 403
    assert "write:input_requests" in refused.text
    assert client.get(f"/api/projects/{project.id}/setup", headers=headers).status_code == 200


def test_listing_pages_and_open_cards_are_bounded(
    admin_client: TestClient,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.modules.agent_input_requests import service

    monkeypatch.setattr(service, "MAX_PENDING_PER_PROJECT", 3)
    ids = [
        _create(admin_client, project, {"kind": "free_text", "title": f"Question {n}"})["id"]
        for n in range(3)
    ]
    refused = admin_client.post(
        f"/api/projects/{project.id}/input-requests",
        json={"kind": "free_text", "title": "One too many"},
    )
    assert refused.status_code == 422
    assert "unanswered decision cards" in refused.text

    base = f"/api/projects/{project.id}/input-requests"
    first = admin_client.get(f"{base}?limit=2").json()
    rest = admin_client.get(f"{base}?limit=2&offset=2").json()
    assert len(first) == 2 and len(rest) == 1
    assert {row["id"] for row in first + rest} == set(ids)
    assert admin_client.get(f"{base}?limit=201").status_code == 422
