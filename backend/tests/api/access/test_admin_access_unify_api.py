"""The HTTP boundary of combining dimensions: who reaches it, what it refuses, what it records."""

# ruff: noqa: F811
from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.tests.api.access.test_admin_access_api import _base, admin, member  # noqa: F401

pytestmark = pytest.mark.integration

VOCABULARY = "/api/admin/access/vocabulary"


@pytest.fixture
def second_project(db_session: Session, project: Project) -> Project:
    other = Project(
        id=uuid.uuid4(), tenant_id=project.tenant_id, name="Second", owner_id=project.owner_id
    )
    db_session.add(other)
    db_session.commit()
    return other


def _dimension(client: TestClient, project: Project, kind: str, key: str) -> dict[str, Any]:
    res = client.post(
        f"{_base(project)}/dimensions", json={"kind": kind, "key": key, "name": key.title()}
    )
    assert res.status_code == 201, res.text
    return res.json()


def _key(client: TestClient, project: Project, dimension: dict[str, Any], value: str) -> None:
    res = client.post(f"{_base(project)}/dimensions/{dimension['id']}/keys", json={"value": value})
    assert res.status_code == 201, res.text


def test_only_administrators_with_the_capability_reach_the_routes(
    member: TestClient, project: Project
):
    assert member.get(f"{VOCABULARY}/dimensions").status_code == 403
    body = {
        "survivor_id": str(uuid.uuid4()),
        "merged_ids": [str(uuid.uuid4())],
        "key": "pii",
        "name": "Pii",
    }
    assert member.post(f"{VOCABULARY}/unify", json=body).status_code == 403


def test_unifying_refuses_bad_requests_with_plain_bodies(
    admin: TestClient,
    project: Project,
    second_project: Project,  # noqa: F811
):
    scope = _dimension(admin, project, "scope", "pii")
    other = _dimension(admin, second_project, "scope", "pii")
    base = {"survivor_id": scope["id"], "merged_ids": [other["id"]], "key": "pii", "name": "Pii"}
    assert admin.post(f"{VOCABULARY}/unify", json={**base, "merged_ids": []}).status_code == 422
    assert admin.post(f"{VOCABULARY}/unify", json={**base, "extra": 1}).status_code == 422
    missing = admin.post(f"{VOCABULARY}/unify", json={**base, "merged_ids": [str(uuid.uuid4())]})
    assert missing.status_code == 404, missing.text
    look_alike = admin.post(
        f"{VOCABULARY}/unify",
        json={
            **base,
            "key": f"{uuid.uuid4()}/pii",
        },
    )
    assert look_alike.status_code == 400, look_alike.text


def test_a_marking_needs_the_authority_over_each_project(
    admin: TestClient,
    project: Project,
    second_project: Project,  # noqa: F811
):
    first = _dimension(admin, project, "marking", "secret")
    second = _dimension(admin, second_project, "marking", "secret")
    refused = admin.post(
        f"{VOCABULARY}/unify",
        json={
            "survivor_id": first["id"],
            "merged_ids": [second["id"]],
            "key": "secret",
            "name": "Secret",
        },
    )
    assert refused.status_code == 403, refused.text
    assert "authority" in refused.json()["detail"]
    still = admin.get(f"{VOCABULARY}/dimensions").json()["dimensions"]
    assert {item["id"] for item in still} >= {first["id"], second["id"]}


def test_unifying_scope_dimensions_succeeds_lists_and_is_audited(
    admin: TestClient,
    project: Project,
    second_project: Project,  # noqa: F811
    db_session: Session,
):
    first = _dimension(admin, project, "scope", "region")
    second = _dimension(admin, second_project, "scope", "region")
    _key(admin, project, first, "north")
    _key(admin, second_project, second, "north")
    _key(admin, second_project, second, "south")
    done = admin.post(
        f"{VOCABULARY}/unify",
        json={
            "survivor_id": first["id"],
            "merged_ids": [second["id"]],
            "key": "region",
            "name": "Region",
        },
    )
    assert done.status_code == 200, done.text
    result = done.json()
    assert result["dimension_id"] == first["id"] and result["key"] == "region"
    assert result["counts"]["keys_merged"] == 1 and result["counts"]["keys_moved"] == 1
    listed = {
        item["id"]: item for item in admin.get(f"{VOCABULARY}/dimensions").json()["dimensions"]
    }
    assert second["id"] not in listed
    combined = listed[first["id"]]
    assert combined["tenant_wide"] is True and combined["key"] == "region"
    assert {entry["project_id"] for entry in combined["projects"]} == {
        str(project.id),
        str(second_project.id),
    }
    assert combined["key_count"] == 2
    in_project = admin.get(f"{_base(second_project)}/dimensions").json()["dimensions"]
    assert [(d["id"], d["key"], d["project_count"]) for d in in_project] == [
        (first["id"], "region", 2)
    ]
    # Each project reads the whole combined dimension, including keys the other project made.
    for reader in (project, second_project):
        keys = admin.get(f"{_base(reader)}/dimensions/{first['id']}/keys")
        assert keys.status_code == 200, keys.text
        assert sorted(item["value"] for item in keys.json()["keys"]) == ["north", "south"]
    audited = db_session.execute(
        text(
            "SELECT details FROM audit_log WHERE event_type = 'access.dimensions.unified' "
            "AND target_id = :t"
        ),
        {"t": first["id"]},
    ).scalar_one()
    assert audited["merged_ids"] == [second["id"]]
    assert audited["unification_id"] == result["id"]
    assert set(audited["project_ids"]) == {str(project.id), str(second_project.id)}
