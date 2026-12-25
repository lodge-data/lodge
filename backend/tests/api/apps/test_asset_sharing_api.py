"""The HTTP sharing boundary preserves human accountability and scoped jobs."""

import uuid

from backend.models.access.groups import Group
from backend.models.knowledge.entities import Entity
from backend.tests.api.access.test_admin_access_api import admin as admin
from backend.tests.support.database_roles import owner_role


def _asset(session, project):
    with owner_role(session):
        entity = Entity(
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type="record",
            canonical_name="Sharing API record",
        )
        session.add(entity)
        session.flush()
        identifier = entity.id
    return identifier


def test_sharing_configuration_queues_and_controls_only_its_own_job(
    admin, project, db_session, admin_user
):
    asset, other = _asset(db_session, project), _asset(db_session, project)
    base = f"/api/projects/{project.id}/assets/entity/{asset}/sharing"
    initial = admin.get(base)
    assert initial.status_code == 200, initial.text
    assert not initial.json()["restricted"]
    response = admin.put(
        base,
        json={
            "expected_revision": initial.json()["revision"],
            "general_access": "restricted",
            "recipients": [
                {"principal_kind": "user", "principal_id": str(admin_user.id), "role": "viewer"}
            ],
        },
    )
    assert response.status_code == 200, response.text
    job_id = response.json()["latest_job_id"]
    assert response.json()["recipients"][0]["label"]
    job = admin.get(f"{base}/jobs/{job_id}")
    assert job.status_code == 200 and job.json()["status"] == "queued", job.text
    assert "payload" not in job.json()
    other_base = f"/api/projects/{project.id}/assets/entity/{other}/sharing"
    assert admin.get(f"{other_base}/jobs/{job_id}").status_code == 404
    assert admin.post(f"{other_base}/jobs/{job_id}/cancel").json() == {"changed": False}
    assert admin.post(f"{base}/jobs/{job_id}/cancel").json() == {"changed": True}
    assert admin.get(f"{base}/jobs/{job_id}").json()["status"] == "cancelled"
    assert admin.post(f"{base}/jobs/{job_id}/retry").json() == {"changed": True}
    assert admin.get(f"{base}/jobs/{job_id}").json()["status"] == "queued"


def test_sharing_rejects_foreign_project_and_unreviewed_fields(admin, project, db_session):
    asset = _asset(db_session, project)
    base = f"/api/projects/{project.id}/assets/entity/{asset}/sharing"
    current = admin.get(base).json()
    bad = admin.put(
        base,
        json={
            "expected_revision": current["revision"],
            "general_access": "restricted",
            "recipients": [],
            "actor_id": str(uuid.uuid4()),
        },
    )
    assert bad.status_code == 422
    forged = admin.get(f"/api/projects/{uuid.uuid4()}/assets/entity/{asset}/sharing")
    assert forged.status_code == 404
    assert admin.get(f"{base}/options?principal_kind=user&limit=101").status_code == 422
    assert admin.get(f"{base}/options?principal_kind=user&search=Admin").status_code == 200


def test_delegated_user_credentials_cannot_change_sharing(admin, project, db_session, admin_user):
    from backend.api.auth import get_current_user
    from backend.core.auth.base import AuthUser

    asset = _asset(db_session, project)
    base = f"/api/projects/{project.id}/assets/entity/{asset}/sharing"
    current = admin.get(base).json()
    previous = dict(admin.app.dependency_overrides)
    delegated = AuthUser(
        user_id=str(admin_user.id),
        email=admin_user.email,
        display_name=admin_user.display_name,
        tenant_id=admin_user.tenant_id,
        is_admin=True,
        granted_scopes=["*"],
    )
    admin.app.dependency_overrides[get_current_user] = lambda: delegated
    try:
        response = admin.put(
            base,
            json={
                "expected_revision": current["revision"],
                "general_access": "restricted",
                "recipients": [],
            },
        )
        assert response.status_code == 403, response.text
        assert "interactive" in response.json()["detail"]
    finally:
        admin.app.dependency_overrides.clear()
        admin.app.dependency_overrides.update(previous)


def test_global_admin_project_path_supplies_exact_tenant_scope(
    admin, project, db_session, admin_user
):
    from backend.tests.support.http_fixtures import _token_for

    asset = _asset(db_session, project)
    with owner_role(db_session):
        admin_user.tenant_id = None
        db_session.add(admin_user)
        db_session.flush()
    admin.headers.pop("X-Tenant-ID", None)
    admin.headers["Authorization"] = f"Bearer {_token_for(admin_user)}"
    response = admin.get(f"/api/projects/{project.id}/assets/entity/{asset}/sharing")
    assert response.status_code == 200, response.text
    assert response.json()["restricted"] is False


def test_default_recipient_search_combines_people_and_groups(
    admin, project, db_session, admin_user
):
    asset = _asset(db_session, project)
    with owner_role(db_session):
        admin_user.display_name = "Directory person"
        group = Group(name="Directory team", tenant_id=project.tenant_id)
        db_session.add(group)
        db_session.flush()
        group_id = str(group.id)
    base = f"/api/projects/{project.id}/assets/entity/{asset}/sharing/options"
    response = admin.get(f"{base}?search=Directory&limit=1")
    assert response.status_code == 200, response.text
    result = response.json()
    assert {(item["principal_kind"], item["principal_id"]) for item in result["options"]} == {
        ("user", str(admin_user.id)),
        ("group", group_id),
    }
    assert result["total"] == 2
    assert result["has_more"] is False
    assert admin.get(f"{base}?search=Directory&limit=1&offset=1").json()["options"] == []
