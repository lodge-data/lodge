"""Access change sets over HTTP: agents draft and check, only a person decides."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.api.admin_access import change_sets
from backend.api.auth.dependencies import get_auth_provider
from backend.core.auth.base import AuthUser
from backend.models.access.api_keys import ApiKey
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.tests.support.asset_sharing_api import authenticate

pytestmark = pytest.mark.integration


@pytest.fixture
def admin(admin_client: TestClient, project: Project) -> TestClient:
    admin_client.headers["X-Tenant-ID"] = str(project.tenant_id)
    return admin_client


def _base(project: Project) -> str:
    return f"/api/admin/access/projects/{project.id}"


def _draft(key: str | None = None) -> dict[str, Any]:
    dimension = str(uuid.uuid4())
    body: dict[str, Any] = {
        "title": "Add a team dimension",
        "summary": "Records can be limited by team.",
        "operations": [
            {
                "op": "create_dimension",
                "id": dimension,
                "kind": "scope",
                "key": "team",
                "name": "Team",
            },
            {"op": "create_key", "dimension_id": dimension, "value": "home", "name": "Home"},
        ],
    }
    if key:
        body["idempotency_key"] = key
    return body


def _act_as(monkeypatch, user: User, **identity: Any) -> None:
    delegated = AuthUser(
        user_id=str(user.id),
        email=user.email,
        display_name=user.display_name,
        tenant_id=user.tenant_id,
        is_admin=True,
        **identity,
    )

    async def resolve(_token):
        return delegated

    # Keep the real dependency so it stamps tenant and principal; replace only
    # the provider's already-verified identity.
    monkeypatch.setattr(get_auth_provider(), "validate_access_token", resolve)


def test_setup_validate_and_draft_without_changing_access(admin: TestClient, project: Project):
    setup = admin.get(f"{_base(project)}/setup")
    assert setup.status_code == 200, setup.text
    assert {"dimensions", "rules", "roles", "members", "person_links"} <= set(setup.json())

    invalid = _draft()
    invalid["operations"][1]["dimension_id"] = str(uuid.uuid4())
    checked = admin.post(f"{_base(project)}/change-sets/validate", json=invalid)
    assert checked.status_code == 200, checked.text
    assert checked.json()["valid"] is False and checked.json()["operation"] == 2
    assert admin.post(f"{_base(project)}/change-sets/validate", json=_draft()).json() == {
        "valid": True,
        "error": None,
        "operation": None,
    }
    assert admin.get(f"{_base(project)}/dimensions").json()["dimensions"] == []

    body = _draft("team-1")
    first = admin.post(f"{_base(project)}/change-sets", json=body)
    assert first.status_code == 201, first.text
    change = first.json()
    assert change["status"] == "pending" and change["input_request_id"]
    replay = admin.post(f"{_base(project)}/change-sets", json=body)
    assert replay.status_code == 200, replay.text
    assert replay.json()["id"] == change["id"]
    reused = admin.post(f"{_base(project)}/change-sets", json={**body, "title": "Something else"})
    assert reused.status_code == 409

    listed = admin.get(f"{_base(project)}/change-sets?status=pending").json()["change_sets"]
    assert [item["id"] for item in listed] == [change["id"]]
    assert admin.get(f"{_base(project)}/dimensions").json()["dimensions"] == []


def test_reads_send_the_whole_body(admin: TestClient, project: Project, monkeypatch):
    built: list[Any] = []

    def record(module: Any, name: str) -> None:
        build = getattr(module, name)

        def recorded(*args: Any) -> Any:
            built.append(build(*args))
            return built[-1]

        monkeypatch.setattr(module, name, recorded)

    record(change_sets.reads, "change_set_read")
    record(change_sets, "setup_document")
    change = admin.post(f"{_base(project)}/change-sets", json=_draft()).json()
    assert change["preview"]["status"] == "queued"
    assert change == built[-1]
    read = admin.get(f"{_base(project)}/change-sets/{change['id']}").json()
    assert read == built[-1] == change
    assert admin.get(f"{_base(project)}/change-sets").json() == {"change_sets": [change]}
    setup = admin.get(f"{_base(project)}/setup").json()
    assert setup["members"] and setup["roles"] and setup["capabilities"]
    assert setup == built[-1]

    started = admin.post(f"{_base(project)}/who-sees-what", json={})
    assert started.status_code == 202, started.text
    assert set(started.json()) == {"job_id"}
    job_id = started.json()["job_id"]
    assert admin.get(f"{_base(project)}/who-sees-what/{job_id}").json() == {
        "job_id": job_id,
        "status": "queued",
        "error": None,
        "result": None,
    }


def test_rejection_leaves_nothing_and_closes_the_card(admin: TestClient, project: Project):
    change = admin.post(f"{_base(project)}/change-sets", json=_draft()).json()
    card = f"/api/projects/{project.id}/input-requests/{change['input_request_id']}"
    assert admin.post(f"{card}/answer", json={"answer": True}).status_code == 409
    assert admin.post(f"{card}/dismiss").status_code == 409

    rejected = admin.post(
        f"{_base(project)}/change-sets/{change['id']}/reject", json={"note": "No"}
    )
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["status"] == "rejected"
    assert admin.get(card).json()["status"] != "pending"
    approve = admin.post(f"{_base(project)}/change-sets/{change['id']}/approve", json={})
    assert approve.status_code == 409
    assert admin.get(f"{_base(project)}/dimensions").json()["dimensions"] == []


def test_approval_waits_for_the_preview(admin: TestClient, project: Project):
    change = admin.post(f"{_base(project)}/change-sets", json=_draft()).json()
    approve = admin.post(f"{_base(project)}/change-sets/{change['id']}/approve", json={})
    assert approve.status_code == 409, approve.text
    assert admin.get(f"{_base(project)}/dimensions").json()["dimensions"] == []


def test_an_api_key_drafts_but_cannot_decide(
    admin: TestClient, project: Project, admin_user: User, db_session: Session, monkeypatch
):
    key = ApiKey(
        tenant_id=project.tenant_id,
        user_id=admin_user.id,
        name="coding agent",
        key_hash=uuid.uuid4().hex * 2,
        key_prefix="lk_test0",
        created_by=admin_user.id,
    )
    db_session.add(key)
    db_session.commit()
    _act_as(
        monkeypatch,
        admin_user,
        granted_scopes=["read:access", "write:access"],
        api_key_id=key.id,
    )
    drafted = admin.post(f"{_base(project)}/change-sets", json=_draft())
    assert drafted.status_code == 201, drafted.text
    assert drafted.json()["requested_via"] == "api_key"
    change_id = drafted.json()["id"]
    for decision in ("approve", "reject", "revert"):
        refused = admin.post(f"{_base(project)}/change-sets/{change_id}/{decision}", json={})
        assert refused.status_code == 403, (decision, refused.text)
    assert admin.get(f"{_base(project)}/change-sets/{change_id}").json()["status"] == "pending"


def test_a_service_account_cannot_draft_or_decide(
    admin: TestClient, project: Project, admin_user: User, monkeypatch
):
    change = admin.post(f"{_base(project)}/change-sets", json=_draft()).json()
    _act_as(monkeypatch, admin_user, principal_kind="service_account")
    refused = admin.post(f"{_base(project)}/change-sets", json=_draft())
    assert refused.status_code == 403
    assert "on behalf of a person" in refused.text
    assert admin.post(f"{_base(project)}/change-sets/validate", json=_draft()).status_code == 403
    decided = admin.post(f"{_base(project)}/change-sets/{change['id']}/approve", json={})
    assert decided.status_code == 403


def test_a_member_without_access_authority_is_refused(
    admin: TestClient, project: Project, normal_user: User
):
    change = admin.post(f"{_base(project)}/change-sets", json=_draft()).json()
    # admin_client and user_client share one client, so switch its identity.
    authenticate(admin, normal_user)
    assert admin.get(f"{_base(project)}/setup").status_code == 403
    assert admin.post(f"{_base(project)}/change-sets", json=_draft()).status_code == 403
    approve = admin.post(f"{_base(project)}/change-sets/{change['id']}/approve", json={})
    assert approve.status_code == 403
