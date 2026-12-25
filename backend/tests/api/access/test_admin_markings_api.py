"""Canonical marking HTTP controls preserve the original delegated authority boundary."""

import pytest
from sqlalchemy import text

from backend.api.auth.dependencies import get_auth_provider
from backend.core.auth.base import AuthUser
from backend.tests.support.asset_sharing_api import authenticate
from backend.tests.support.database_roles import owner_role

pytestmark = pytest.mark.integration


@pytest.fixture
def world(client, db_session, project, admin_user, normal_user):
    normal_user.tenant_id = project.tenant_id
    db_session.add(normal_user)
    db_session.commit()
    authenticate(client, admin_user)
    client.headers["X-Tenant-ID"] = str(project.tenant_id)
    base = f"/api/admin/access/projects/{project.id}/markings"
    result = client.post(
        base,
        json={"value": "confidential", "name": "Confidential", "default_operations": ["export"]},
    )
    assert result.status_code == 201, result.text
    key = result.json()
    with owner_role(db_session):
        db_session.execute(
            text(
                "INSERT INTO access_key_authorities(tenant_id,project_id,dimension_id,key_id,"
                "holder_kind,holder_id,may_grant,may_assign,may_remove) "
                "VALUES(:t,:p,:d,:k,'user',:u,true,true,true)"
            ),
            {
                "t": project.tenant_id,
                "p": project.id,
                "d": key["dimension_id"],
                "k": key["id"],
                "u": normal_user.id,
            },
        )
        db_session.commit()
    return base, key


def test_original_vocabulary_capabilities_configure_only_canonical_keys(
    client, world, project, db_session
):
    base, key = world
    listed = client.get(base)
    assert listed.status_code == 200 and listed.json()["markings"][0]["id"] == key["id"]
    assert listed.json()["markings"][0]["default_operations"] == ["export"]
    assert not any(listed.json()["markings"][0]["caller"].values())
    changed = client.patch(
        f"{base}/{key['id']}", json={"name": "Reviewed", "default_operations": ["agent"]}
    )
    assert changed.status_code == 200 and changed.json()["default_operations"] == ["agent"]
    assert client.patch(f"{base}/{key['id']}", json={"value": "change-code"}).status_code == 422
    assert client.patch(f"{base}/{key['id']}", json={"name": "   "}).status_code == 422
    assert (
        client.post(base, json={"value": "x", "name": "X", "default_operations": []}).status_code
        == 422
    )
    assert (
        client.post(
            base, json={"value": "x", "name": "X", "default_operations": ["unknown"]}
        ).status_code
        == 422
    )
    assert client.get("/api/admin/access/markings/projects?limit=1").json()["total"] >= 1
    assert client.get(f"{base}/{key['id']}/authorities").json()["items"][0]["holder_name"]
    # Defining a marking confers no ability to clear a person for it.
    denied = db_session.begin_nested()
    try:
        assert client.get(f"{base}/{key['id']}/clearances").status_code == 403
    finally:
        denied.rollback()


def test_operator_discovery_and_clearances_use_named_exact_key_recipients(
    client, world, normal_user, db_session, project
):
    base, key = world
    authenticate(client, normal_user)
    discovered = client.get("/api/admin/access/markings/operated?limit=1")
    assert discovered.status_code == 200 and discovered.json()["total"] == 1
    assert discovered.json()["markings"][0]["caller"] == {
        "may_grant": True,
        "may_assign": True,
        "may_remove": True,
    }
    principals = client.get(f"{base}/{key['id']}/principals?holder_kind=user&query=user")
    assert principals.status_code == 200
    assert principals.json()["items"] == [
        {"id": str(normal_user.id), "name": normal_user.display_name, "email": normal_user.email}
    ]
    granted = client.put(
        f"{base}/{key['id']}/clearances",
        json={
            "holder_kind": "user",
            "holder_id": str(normal_user.id),
            "enabled": True,
            "justification": "Roster reviewed",
        },
    )
    assert granted.status_code == 200 and granted.json()["work_id"], granted.text
    listed = client.get(f"{base}/{key['id']}/clearances")
    assert listed.status_code == 200
    assert listed.json()["items"][0]["holder_name"] == normal_user.display_name
    assert listed.json()["items"][0]["holder_kind"] == "user"
    assert listed.json()["items"][0]["holder_id"] == str(normal_user.id)
    assert client.get(f"/api/admin/access/projects/{project.id}/rules").status_code == 403
    work_id = granted.json()["work_id"]
    assert client.get(f"{base}/{key['id']}/jobs/{work_id}").json()["status"] == "queued"
    assert client.post(f"{base}/{key['id']}/jobs/{work_id}/cancel").status_code == 202
    assert client.get(f"{base}/{key['id']}/jobs/{work_id}").json()["status"] == "cancelled"
    assert client.post(f"{base}/{key['id']}/jobs/{work_id}/retry").status_code == 202
    revoked = client.put(
        f"{base}/{key['id']}/clearances",
        json={"holder_kind": "user", "holder_id": str(normal_user.id), "enabled": False},
    )
    assert revoked.status_code == 200
    assert client.get(f"{base}/{key['id']}/clearances").json()["items"][0]["enabled"] is False
    assert client.get(f"{base}/{key['id']}/jobs?limit=1").json()["total"] == 2


@pytest.mark.parametrize("credential", ["api_key", "service_account"])
def test_delegated_credentials_cannot_exercise_personal_marking_authority(
    client, world, normal_user, credential, monkeypatch
):
    base, key = world
    delegated = AuthUser(
        user_id=str(normal_user.id),
        email=normal_user.email,
        display_name=normal_user.display_name,
        tenant_id=normal_user.tenant_id,
        principal_kind="service_account" if credential == "service_account" else "user",
        granted_scopes=["write:admin"] if credential == "api_key" else None,
    )

    async def delegated_identity(_token):
        return delegated

    # Keep the real auth dependency so it stamps the actual tenant/principal;
    # replace only the provider's already-verified identity result.
    monkeypatch.setattr(get_auth_provider(), "validate_access_token", delegated_identity)
    refused = client.put(
        f"{base}/{key['id']}/clearances",
        json={"holder_kind": "user", "holder_id": str(normal_user.id), "enabled": True},
    )
    assert refused.status_code == 403, refused.text
    assert ("interactive session" if credential == "api_key" else "service account") in refused.text
    assert client.get("/api/admin/access/markings/operated").status_code == 403


def test_legacy_marking_routes_are_removed(client, world):
    _, key = world
    for path in (
        "/api/admin/markings",
        "/api/admin/markings/operated",
        "/api/admin/markings/operated/principals",
        f"/api/admin/markings/{key['id']}/authorities",
        "/api/admin/marking-assignments",
    ):
        assert client.get(path).status_code == 404
    assert client.post("/api/admin/markings", json={}).status_code == 404


def test_assignment_and_removal_wake_the_worker_without_returning_a_work_id(
    client, world, normal_user, db_session, project, monkeypatch
):
    from backend.models.knowledge.entities import Entity
    from backend.workers import access_governance

    base, key = world
    kicks = []
    monkeypatch.setattr(access_governance, "kick_access_governance", lambda: kicks.append(True))
    with owner_role(db_session):
        record = Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="record",
            canonical_name="Queued marking source",
        )
        db_session.add(record)
        db_session.commit()
        record_id = record.id
    authenticate(client, normal_user)
    assigned = client.post(
        f"{base}/{key['id']}/assignments",
        json={"target_kind": "entity", "target_id": str(record_id), "operations": ["agent"]},
    )
    assert assigned.status_code == 201, assigned.text
    assert not assigned.json().get("work_id")
    assert len(kicks) == 1
    removed = client.delete(f"{base}/{key['id']}/assignments/{assigned.json()['id']}")
    assert removed.status_code == 200, removed.text
    assert len(kicks) == 2
