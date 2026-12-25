"""Authorization boundaries for agent approvals and sandbox egress policy."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.agent import approvals
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.modules.permissions import add_member
from backend.tests.api.agent.conversation_test_helpers import auth_headers, seed_conversation

pytestmark = pytest.mark.integration


def test_owner_can_list_and_answer_pending_approval(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    redis_client,
) -> None:
    conversation = seed_conversation(db_session, project, admin_user)
    request = approvals.create_request(
        conversation.id,
        kind="ontology_write",
        subject="ontology:people",
        reason="Create the Person type",
    )

    listing = admin_client.get(f"/api/research/conversations/{conversation.id}/approvals")
    assert listing.status_code == 200
    assert [item["request_id"] for item in listing.json()] == [request.request_id]

    decision = admin_client.post(
        (f"/api/research/conversations/{conversation.id}/approvals/{request.request_id}"),
        json={"decision": "approve_once"},
    )
    assert decision.status_code == 200
    assert decision.json() == {
        "status": "recorded",
        "request_id": request.request_id,
    }


def test_other_project_member_cannot_read_or_answer_conversation_approval(
    client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    normal_user: User,
    redis_client,
) -> None:
    add_member(
        db_session,
        project_id=project.id,
        user_id=normal_user.id,
        role="viewer",
    )
    conversation = seed_conversation(db_session, project, admin_user)
    request = approvals.create_request(
        conversation.id,
        kind="ontology_write",
        subject="ontology:people",
        reason="Create the Person type",
    )
    headers = auth_headers(normal_user)

    listing = client.get(
        f"/api/research/conversations/{conversation.id}/approvals",
        headers=headers,
    )
    decision = client.post(
        (f"/api/research/conversations/{conversation.id}/approvals/{request.request_id}"),
        headers=headers,
        json={"decision": "approve_once"},
    )

    assert listing.status_code == 404
    assert decision.status_code == 404


def test_only_project_admin_can_replace_egress_allowlist(
    admin_client: TestClient,
    client: TestClient,
    db_session: Session,
    project: Project,
    normal_user: User,
) -> None:
    add_member(
        db_session,
        project_id=project.id,
        user_id=normal_user.id,
        role="viewer",
    )

    update = admin_client.put(
        f"/api/research/projects/{project.id}/egress-allowlist",
        json={"hosts": ["UWBadgers.com.", "uwbadgers.com"]},
    )
    assert update.status_code == 200
    assert update.json() == ["uwbadgers.com"]

    viewer_update = client.put(
        f"/api/research/projects/{project.id}/egress-allowlist",
        headers=auth_headers(normal_user),
        json={"hosts": ["evil.example.com"]},
    )
    assert viewer_update.status_code == 404

    listing = client.get(
        f"/api/research/projects/{project.id}/egress-allowlist",
        headers=auth_headers(normal_user),
    )
    assert listing.status_code == 200
    assert listing.json() == ["uwbadgers.com"]


def test_egress_allowlist_rejects_oversized_host(
    admin_client: TestClient,
    project: Project,
) -> None:
    response = admin_client.put(
        f"/api/research/projects/{project.id}/egress-allowlist",
        json={"hosts": ["x" * 254]},
    )
    assert response.status_code == 422


def test_unknown_approval_id_does_not_disclose_other_requests(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    redis_client,
) -> None:
    conversation = seed_conversation(db_session, project, admin_user)

    response = admin_client.post(
        (f"/api/research/conversations/{conversation.id}/approvals/{uuid.uuid4().hex}"),
        json={"decision": "approve_once"},
    )

    assert response.status_code == 404
