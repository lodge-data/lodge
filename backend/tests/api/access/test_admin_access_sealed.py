"""The HTTP boundary preserves independent sealed review and cancellable publication."""

import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.models.access.users import User
from backend.tests.api.access.test_admin_access_api import admin as admin
from backend.tests.integration.misc.test_sealed_requirements import _prepare
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.support.http_fixtures import _token_for


def _world(admin, admin_user, owner_engine, access_fixture):
    f = access_fixture
    entity, key, _, second = _prepare(owner_engine, f)
    with Session(owner_engine) as session:
        person = session.get(User, uuid.UUID(second.principal_id))
        person.is_admin = True
        session.add(person)
        session.execute(
            text(
                "INSERT INTO access_key_authorities(tenant_id,project_id,dimension_id,key_id,"
                "holder_kind,holder_id,may_remove) SELECT :tenant,:project,dimension_id,:key,"
                "'user',:actor,true FROM access_keys WHERE id=:key"
            ),
            {"tenant": f.tenant, "project": f.project, "key": key, "actor": admin_user.id},
        )
        session.commit()
        session.refresh(person)
        second_token = _token_for(person)
    admin.headers["X-Tenant-ID"] = str(f.tenant)
    return f"/api/admin/access/projects/{f.project}", entity, key, second_token


@pytest.fixture
def sealed_world(admin, admin_user, owner_engine, access_fixture, db_session):
    result = _world(admin, admin_user, owner_engine, access_fixture)
    try:
        yield result
    finally:
        # HTTP commits are nested in the test transaction. Release its foreign-key
        # locks before the independently committed owner world deletes its assets.
        db_session.close()
        db_session.get_bind().rollback()


def test_two_authenticated_people_queue_cancellable_sealed_removal(admin, sealed_world):
    base, _, _, second_token = sealed_world
    listed = admin.get(f"{base}/sealed-requirements?limit=1")
    assert listed.status_code == 200, listed.text
    floor = listed.json()["items"][0]
    assert "Complete protected value" not in listed.text
    path = f"{base}/sealed-requirements/{floor['id']}/approvals"
    body = {
        "expected_version": floor["version"],
        "expected_digest": floor["evidence_digest"],
        "reason": "Reviewed the exact current protected record",
    }
    first = admin.post(path, json=body)
    assert first.status_code == 200, first.text
    assert first.json()["status"] == "pending"
    assert len(first.json()["approvals"]) == 1
    duplicate = admin.post(path, json=body)
    assert duplicate.status_code == 200, duplicate.text
    assert duplicate.json()["status"] == "pending"
    assert len(duplicate.json()["approvals"]) == 1
    own = first.json()["approvals"][0]
    withdrawn = admin.delete(f"{path}/{own['approval_id']}")
    assert withdrawn.status_code == 200, withdrawn.text
    assert withdrawn.json()["withdrawn"] is True
    renewed = admin.post(path, json=body)
    assert renewed.status_code == 200, renewed.text
    admin.headers["Authorization"] = f"Bearer {second_token}"
    queued = admin.post(path, json=body)
    assert queued.status_code == 200, queued.text
    assert queued.json()["status"] == "queued" and queued.json()["work_id"]
    work_id = queued.json()["work_id"]
    job = admin.get(f"{base}/jobs/{work_id}")
    assert job.status_code == 200 and job.json()["status"] == "queued", job.text
    cancelled = admin.post(f"{base}/jobs/{work_id}/cancel")
    assert cancelled.status_code == 202, cancelled.text
    assert admin.get(f"{base}/jobs/{work_id}").json()["status"] == "cancelled"


def test_sealed_review_rejects_forged_second_person_and_invalid_evidence(
    admin, sealed_world, db_session
):
    base, _, _, _ = sealed_world
    assert admin.get(f"{base}/sealed-requirements?cursor=invalid").status_code == 422
    floor = admin.get(f"{base}/sealed-requirements").json()["items"][0]
    path = f"{base}/sealed-requirements/{floor['id']}/approvals"
    body = {
        "expected_version": floor["version"],
        "expected_digest": floor["evidence_digest"],
        "reason": "Reviewed",
    }
    forged = admin.post(path, json={**body, "second_approver_id": str(uuid.uuid4())})
    assert forged.status_code == 422
    assert admin.post(path, json={**body, "reason": "   "}).status_code == 422
    stale = admin.post(path, json={**body, "expected_digest": "0" * 64})
    assert stale.status_code == 409, stale.text
    db_session.rollback()
    assert admin.get(f"{base}/sealed-requirements").json()["items"][0]["approvals"] == []


def test_sealed_keys_keep_their_creation_mode(admin, project):
    base = f"/api/admin/access/projects/{project.id}"
    dimension = admin.post(
        f"{base}/dimensions", json={"kind": "marking", "key": "sealed", "name": "Sealed"}
    ).json()
    created = admin.post(
        f"{base}/dimensions/{dimension['id']}/keys",
        json={"value": "Restricted", "sealed": True},
    )
    assert created.status_code == 201 and created.json()["sealed"] is True, created.text
    key = created.json()
    listed = admin.get(f"{base}/dimensions/{dimension['id']}/keys").json()["keys"]
    assert listed[0]["sealed"] is True
    changed = admin.patch(
        f"{base}/dimensions/{dimension['id']}/keys/{key['id']}",
        json={"name": "Renamed", "sealed": False},
    )
    assert changed.status_code == 422
