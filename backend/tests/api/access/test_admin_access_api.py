"""The access administration surface: dimensions, rules, people and what they refuse."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.modules.permissions.data_access import vocabulary
from backend.tests.support.database_roles import owner_role

pytestmark = pytest.mark.integration


@pytest.fixture
def admin(admin_client: TestClient, project: Project) -> TestClient:
    admin_client.headers["X-Tenant-ID"] = str(project.tenant_id)
    return admin_client


@pytest.fixture
def member(user_client: TestClient, project: Project) -> TestClient:
    user_client.headers["X-Tenant-ID"] = str(project.tenant_id)
    return user_client


def _base(project: Project) -> str:
    return f"/api/admin/access/projects/{project.id}"


def _scope_dimension(client: TestClient, project: Project, key: str = "athlete") -> dict[str, Any]:
    res = client.post(
        f"{_base(project)}/dimensions", json={"kind": "scope", "key": key, "name": "Athlete"}
    )
    assert res.status_code == 201, res.text
    return res.json()


def _classification(dimension_id: str, marking: str | None = None) -> dict[str, Any]:
    return {
        "kind": "classification",
        "selector": {"asset_kinds": ["entity"], "entity_types": ["athlete"]},
        "scopes": [
            {
                "dimension_id": dimension_id,
                "values": {"source": "field", "path": ["properties", "athlete_id"]},
            }
        ],
        "markings": [marking] if marking else [],
    }


def test_dimensions_and_keys_are_managed_and_protected(admin: TestClient, project: Project):
    dimension = _scope_dimension(admin, project)
    assert dimension["key_count"] == 0
    assert dimension["case_sensitive"] is False
    key = admin.post(
        f"{_base(project)}/dimensions/{dimension['id']}/keys",
        json={"value": "Quality", "name": "Quality"},
    )
    assert key.status_code == 201, key.text
    assert key.json()["value"] == "quality"
    listed = admin.get(f"{_base(project)}/dimensions/{dimension['id']}/keys?q=qual")
    assert [k["name"] for k in listed.json()["keys"]] == ["Quality"]
    assert admin.get(f"{_base(project)}/dimensions").json()["dimensions"][0]["key_count"] == 1
    duplicate = admin.post(
        f"{_base(project)}/dimensions", json={"kind": "scope", "key": "athlete", "name": "x"}
    )
    assert duplicate.status_code == 400
    reserved = admin.post(
        f"{_base(project)}/dimensions", json={"kind": "marking", "key": "lodge_system", "name": "x"}
    )
    assert reserved.status_code == 400
    refused = admin.delete(f"{_base(project)}/dimensions/{dimension['id']}")
    assert refused.status_code == 409
    assert (
        admin.delete(
            f"{_base(project)}/dimensions/{dimension['id']}/keys/{key.json()['id']}"
        ).status_code
        == 204
    )
    assert admin.delete(f"{_base(project)}/dimensions/{dimension['id']}").status_code == 204


def test_a_rule_in_use_keeps_its_dimension(admin: TestClient, project: Project):
    dimension = _scope_dimension(admin, project)
    created = admin.post(
        f"{_base(project)}/rules",
        json={"name": "Athlete scope", "definition": _classification(dimension["id"])},
    )
    assert created.status_code == 201, created.text
    rule = created.json()
    assert rule["version"] == 1
    assert admin.delete(f"{_base(project)}/dimensions/{dimension['id']}").status_code == 409
    stale = admin.put(
        f"{_base(project)}/rules/{rule['id']}", json={"expected_version": 7, "enabled": False}
    )
    assert stale.status_code == 409
    updated = admin.put(
        f"{_base(project)}/rules/{rule['id']}", json={"expected_version": 1, "enabled": False}
    )
    assert updated.status_code == 200 and updated.json()["version"] == 2
    listed = admin.get(f"{_base(project)}/rules").json()["rules"]
    assert [r["name"] for r in listed] == ["Athlete scope"]
    assert listed[0]["application"]["kind"] == "rule_remove"
    assert admin.delete(f"{_base(project)}/rules/{rule['id']}").status_code == 204
    assert admin.delete(f"{_base(project)}/dimensions/{dimension['id']}").status_code == 204


def test_dimension_case_mode_remains_visible(admin, project, db_session):
    with owner_role(db_session):
        dimension = vocabulary.create_dimension(
            db_session,
            project.id,
            kind="scope",
            key="exact_subject",
            name="Exact subject",
            case_sensitive=True,
        )
    db_session.commit()
    listed = admin.get(f"{_base(project)}/dimensions")
    assert listed.status_code == 200, listed.text
    actual = next(item for item in listed.json()["dimensions"] if item["id"] == str(dimension.id))
    assert actual["case_sensitive"] is True


def test_people_list_excludes_inactive_people(admin, project, normal_user, db_session):
    normal_user.tenant_id = project.tenant_id
    normal_user.is_active = False
    db_session.add(normal_user)
    db_session.commit()
    listed = admin.get(f"{_base(project)}/people?q={normal_user.email}")
    assert listed.status_code == 200, listed.text
    assert listed.json()["people"] == []


def test_invalid_rules_are_refused_with_a_reason(admin: TestClient, project: Project):
    dimension = _scope_dimension(admin, project)
    unknown = _classification(str(uuid.uuid4()))
    res = admin.post(f"{_base(project)}/rules", json={"name": "Bad", "definition": unknown})
    assert res.status_code == 400 and "scope dimension" in res.json()["detail"]
    empty = {"kind": "classification", "selector": {"asset_kinds": ["entity"]}, "scopes": []}
    res = admin.post(f"{_base(project)}/rules", json={"name": "Empty", "definition": empty})
    assert res.status_code == 400
    wide = _classification(dimension["id"])
    wide["properties"] = ["__lodge_reserved"]
    res = admin.post(f"{_base(project)}/rules", json={"name": "Props", "definition": wide})
    assert res.status_code == 400


def test_markings_need_authority_even_for_an_administrator(admin: TestClient, project: Project):
    scope = _scope_dimension(admin, project)
    marking = admin.post(
        f"{_base(project)}/dimensions", json={"kind": "marking", "key": "pii", "name": "PII"}
    ).json()
    key = admin.post(
        f"{_base(project)}/dimensions/{marking['id']}/keys", json={"value": "pii"}
    ).json()
    rule = _classification(scope["id"], key["id"])
    refused = admin.post(f"{_base(project)}/rules", json={"name": "Mark", "definition": rule})
    assert refused.status_code == 403
    assert "assign" in refused.json()["detail"]


def test_previews_and_checks_are_queued_jobs(admin: TestClient, project: Project):
    dimension = _scope_dimension(admin, project)
    queued = admin.post(
        f"{_base(project)}/rules/preview", json={"definition": _classification(dimension["id"])}
    )
    assert queued.status_code == 202, queued.text
    job = admin.get(f"{_base(project)}/jobs/{queued.json()['job_id']}").json()
    assert job["status"] == "queued" and job["kind"] == "rule_preview"
    cancelled = admin.post(f"{_base(project)}/jobs/{job['id']}/cancel")
    assert cancelled.status_code == 202
    check = admin.post(
        f"{_base(project)}/check",
        json={
            "principal_kind": "user",
            "principal_id": str(uuid.uuid4()),
            "asset_kind": "entity",
            "record_id": str(uuid.uuid4()),
        },
    )
    assert check.status_code == 202


def test_people_show_links_and_direct_grants(
    admin: TestClient, admin_user, project: Project, db_session
):
    admin_user.tenant_id = project.tenant_id
    db_session.add(admin_user)
    db_session.commit()
    dimension = _scope_dimension(admin, project)
    key = admin.post(
        f"{_base(project)}/dimensions/{dimension['id']}/keys", json={"value": "a1"}
    ).json()
    people = admin.get(f"{_base(project)}/people?q=admin").json()
    assert any(p["id"] == str(admin_user.id) for p in people["people"])
    direct = admin.put(
        f"{_base(project)}/people/user/{admin_user.id}/direct", json={"key_ids": [key["id"]]}
    )
    assert direct.status_code == 200, direct.text
    person = admin.get(f"{_base(project)}/people/user/{admin_user.id}").json()
    assert person["principal"]["email"] == admin_user.email
    cleared = admin.put(f"{_base(project)}/people/user/{admin_user.id}/direct", json={})
    assert cleared.status_code == 200 and cleared.json()["rule_id"] is None


def test_access_administration_requires_its_capabilities(member: TestClient, project: Project):
    assert member.get(f"{_base(project)}/dimensions").status_code == 403
    assert (
        member.post(f"{_base(project)}/rules", json={"name": "x", "definition": {}}).status_code
        == 403
    )
    assert member.get(f"{_base(project)}/people").status_code == 403
    assert member.post(f"{_base(project)}/check", json={}).status_code == 403


def test_role_choices_distinguish_tenant_and_project_authority(admin, project, db_session):
    from sqlalchemy import text

    from backend.models.access.role_definitions import RoleDefinition

    roles = [
        RoleDefinition(tenant_id=tenant, project_id=scope, key="access_choice", name="Reviewers")
        for tenant, scope in (
            (None, None),
            (project.tenant_id, None),
            (project.tenant_id, project.id),
        )
    ]
    with owner_role(db_session):
        db_session.add_all(roles)
        db_session.flush()
        tenant_name = db_session.scalar(
            text("SELECT name FROM tenants WHERE id=:id"), {"id": project.tenant_id}
        )
        expected = {
            str(roles[0].id): "Reviewers (all tenants)",
            str(roles[1].id): f"Reviewers (tenant: {tenant_name})",
            str(roles[2].id): f"Reviewers (project: {project.name})",
        }
    db_session.commit()
    response = admin.get(f"{_base(project)}/options")
    assert response.status_code == 200, response.text
    actual = {role["id"]: role["name"] for role in response.json()["roles"]}
    assert {key: actual[key] for key in expected} == expected


def test_global_administrator_can_explicitly_appoint_self_without_listing_other_global_users(
    admin,
    admin_user,
    project,
    db_session,
):
    from backend.models.access.users import User

    assert admin_user.tenant_id is None and admin_user.is_admin
    other = User(
        email=f"global-{uuid.uuid4()}@example.test", display_name="Other operator", is_admin=True
    )
    with owner_role(db_session):
        db_session.add(other)
        db_session.flush()
        other_id = str(other.id)
    db_session.commit()
    options = admin.get(f"{_base(project)}/options")
    assert options.status_code == 200, options.text
    choices = {person["id"] for person in options.json()["users"]}
    assert str(admin_user.id) in choices and other_id not in choices
    people = admin.get(f"{_base(project)}/people")
    assert people.status_code == 200, people.text
    assert str(admin_user.id) in {person["id"] for person in people.json()["people"]}
    assert other_id not in {person["id"] for person in people.json()["people"]}
    assert admin.get(f"{_base(project)}/people/user/{admin_user.id}").status_code == 200
    assert admin.get(f"{_base(project)}/people/user/{other_id}").status_code == 404
    dimension = admin.post(
        f"{_base(project)}/dimensions",
        json={"kind": "marking", "key": "self_approval", "name": "Approval"},
    ).json()
    key = admin.post(
        f"{_base(project)}/dimensions/{dimension['id']}/keys", json={"value": "approved"}
    ).json()
    definition = {
        "kind": "classification",
        "selector": {"asset_kinds": ["file"]},
        "markings": [key["id"]],
        "operations": ["export"],
    }
    refused = admin.post(
        f"{_base(project)}/rules", json={"name": "Export approval", "definition": definition}
    )
    assert refused.status_code == 403, refused.text
    outsider = admin.put(
        f"{_base(project)}/authorities",
        json={
            "dimension_id": dimension["id"],
            "holder_kind": "user",
            "holder_id": other_id,
            "may_assign": True,
        },
    )
    assert outsider.status_code == 404, outsider.text
    authority = admin.put(
        f"{_base(project)}/authorities",
        json={
            "dimension_id": dimension["id"],
            "holder_kind": "user",
            "holder_id": str(admin_user.id),
            "may_assign": True,
            "may_grant": True,
        },
    )
    assert authority.status_code == 200, authority.text
    created = admin.post(
        f"{_base(project)}/rules", json={"name": "Export approval", "definition": definition}
    )
    assert created.status_code == 201, created.text
    # Appointment permits configuration; it does not grant the content clearance.
    person = admin.get(f"{_base(project)}/people/user/{admin_user.id}")
    assert person.status_code == 200, person.text
    assert not person.json()["grants"]


def test_record_keys_are_searched_and_sorted_by_their_record_name(
    admin: TestClient, project: Project, db_session: Session
) -> None:
    records: dict[str, Entity] = {}
    for name in ("Zed Athlete", "Amy Athlete"):
        records[name] = Entity(
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type="athlete",
            canonical_name=name,
            mention_count=1,
            properties={},
        )
        db_session.add(records[name])
    db_session.commit()
    dimension = _scope_dimension(admin, project)
    keys_url = f"{_base(project)}/dimensions/{dimension['id']}/keys"
    amy, zed = str(records["Amy Athlete"].id), str(records["Zed Athlete"].id)
    # A value that is not a record id is never cast: it sorts by its own name.
    for value in (zed, "beta", amy, "not-a-uuid"):
        created = admin.post(keys_url, json={"value": value})
        assert created.status_code == 201, created.text

    listed = admin.get(keys_url).json()
    found = admin.get(f"{keys_url}?q=amy").json()

    assert [key["value"] for key in listed["keys"]] == [amy, "beta", "not-a-uuid", zed]
    assert listed["total"] == 4
    assert [key["value"] for key in found["keys"]] == [amy]
