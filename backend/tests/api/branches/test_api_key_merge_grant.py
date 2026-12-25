"""Granting merge:branches, and the tenant confinement of the key admin routes.

The grant is an authority change: only a signed-in administrator may give it,
it is audited, and a tenant administrator can neither grant it to nor see,
revoke or rotate another tenant's keys.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.models.access.api_keys import ApiKey
from backend.models.access.users import User
from backend.models.events.domain_events import DomainEvent
from backend.models.projects.projects import Project
from backend.modules.api_keys.service import issue_api_key
from backend.modules.service_accounts.service import create_service_account
from backend.tests.conftest import DEFAULT_TEST_TENANT_ID, _token_for

pytestmark = pytest.mark.integration


def _user(session: Session, *, tenant_id: uuid.UUID | None, is_admin: bool = False) -> User:
    user = User(
        id=uuid.uuid4(),
        email=f"u-{uuid.uuid4().hex[:8]}@test.local",
        display_name="Key owner",
        hashed_password="x",
        is_active=True,
        is_admin=is_admin,
        tenant_id=tenant_id,
    )
    session.add(user)
    session.commit()
    return user


def _issue(session: Session, owner: User, scopes: list[str]) -> tuple[uuid.UUID, str]:
    issued = issue_api_key(
        session,
        name=f"k-{uuid.uuid4().hex[:8]}",
        created_by=owner.id,
        user_id=owner.id,
        tenant_id=owner.tenant_id,
        scopes=scopes,
    )
    session.commit()
    return issued.id, issued.plaintext


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_signed_in_admin_grants_and_revokes_merge_with_an_audit_event(
    client: TestClient, db_session: Session, admin_user: User
) -> None:
    owner = _user(db_session, tenant_id=DEFAULT_TEST_TENANT_ID)
    key_id, _ = _issue(db_session, owner, ["write:branches"])
    admin = _bearer(_token_for(admin_user))

    granted = client.patch(
        f"/api/api-keys/{key_id}/scopes",
        json={"scopes": ["write:branches", "merge:branches"]},
        headers=admin,
    )
    assert granted.status_code == 200, granted.text
    assert granted.json()["scopes"] == ["merge:branches", "write:branches"]
    events = [
        event
        for event in db_session.exec(
            select(DomainEvent).where(DomainEvent.verb == "api_key.scopes_changed")
        ).all()
        if event.payload.get("api_key_id") == str(key_id)
    ]
    assert len(events) == 1
    event = events[0]
    assert event.payload["api_key_id"] == str(key_id)
    assert event.payload["previous_scopes"] == ["write:branches"]
    assert event.payload["scopes"] == ["merge:branches", "write:branches"]
    assert event.actor_id == admin_user.id

    revoked = client.patch(
        f"/api/api-keys/{key_id}/scopes", json={"scopes": ["write:branches"]}, headers=admin
    )
    assert revoked.status_code == 200, revoked.text
    assert revoked.json()["scopes"] == ["write:branches"]


def test_an_api_key_cannot_manage_keys_or_grant_merge(
    client: TestClient, db_session: Session, admin_user: User
) -> None:
    # Key administration is outside the reviewed key contract, so even an
    # administrator's unrestricted key cannot hand itself, or any key, the merge
    # it was refused, nor rotate a merge holder into a new merge credential.
    own_id, plaintext = _issue(db_session, admin_user, ["write:branches"])
    as_key = _bearer(plaintext)
    holder_id, _ = _issue(db_session, admin_user, ["merge:branches", "write:branches"])

    attempts = [
        (
            "PATCH",
            f"/api/api-keys/{own_id}/scopes",
            {"scopes": ["write:branches", "merge:branches"]},
        ),
        ("POST", "/api/api-keys", {"name": "sneaky", "scopes": ["merge:branches"]}),
        ("POST", "/api/api-keys", {"name": "sneaky", "scopes": ["MERGE:Branches"]}),
        ("POST", f"/api/api-keys/{holder_id}/rotate", {"grace_hours": 1}),
        ("PATCH", f"/api/api-keys/{holder_id}/scopes", {"scopes": ["write:branches"]}),
    ]
    for method, path, body in attempts:
        refused = client.request(method, path, json=body, headers=as_key)
        assert refused.status_code == 403, (method, path, refused.text)
        assert refused.json()["detail"] == "This operation is not available to API keys."

    db_session.expire_all()
    stored = db_session.get(ApiKey, own_id)
    assert stored is not None and stored.scopes == ["write:branches"]
    holder = db_session.get(ApiKey, holder_id)
    assert holder is not None and holder.scopes == ["merge:branches", "write:branches"]


def test_tenant_admin_cannot_reach_another_tenants_keys(
    client: TestClient,
    db_session: Session,
    admin_user: User,
    project: Project,
    provisioned_tenant,
) -> None:
    victim = _user(db_session, tenant_id=DEFAULT_TEST_TENANT_ID)
    victim_key, _ = _issue(db_session, victim, ["write:branches"])
    # Idle for a month and past a rotation grace: what both sweeps collect.
    victim_row = db_session.get(ApiKey, victim_key)
    assert victim_row is not None
    victim_row.created_at = datetime.now(timezone.utc) - timedelta(days=30)
    victim_row.rotation_grace_until = datetime.now(timezone.utc) - timedelta(hours=1)
    db_session.add(victim_row)
    db_session.commit()
    tenant_admin = _user(db_session, tenant_id=provisioned_tenant.id, is_admin=True)
    own_key, _ = _issue(db_session, tenant_admin, ["read:projects"])
    headers = _bearer(_token_for(tenant_admin))

    grant = client.patch(
        f"/api/api-keys/{victim_key}/scopes",
        json={"scopes": ["write:branches", "merge:branches"]},
        headers=headers,
    )
    assert grant.status_code == 404, grant.text
    assert client.delete(f"/api/api-keys/{victim_key}", headers=headers).status_code == 404
    rotated = client.post(
        f"/api/api-keys/{victim_key}/rotate", json={"grace_hours": 1}, headers=headers
    )
    assert rotated.status_code == 404, rotated.text

    listed = client.get("/api/api-keys", headers=headers)
    assert listed.status_code == 200, listed.text
    ids = {row["id"] for row in listed.json()}
    assert str(own_key) in ids and str(victim_key) not in ids

    minted_for_victim = client.post(
        "/api/api-keys",
        json={"name": "cross", "user_id": str(victim.id), "scopes": ["merge:branches"]},
        headers=headers,
    )
    assert minted_for_victim.status_code == 404, minted_for_victim.text
    # Tenant-wide sweeps touch only the caller's tenant.
    swept = client.post("/api/api-keys/revoke-idle", json={"idle_days": 7}, headers=headers)
    assert swept.status_code == 200, swept.text
    assert str(victim_key) not in {str(key) for key in swept.json()["revoked_ids"]}
    finalized = client.post("/api/api-keys/finalize-rotations", headers=headers)
    assert finalized.status_code == 200, finalized.text
    assert str(victim_key) not in {str(key) for key in finalized.json()["finalized_ids"]}

    minted_into_project = client.post(
        "/api/api-keys",
        json={"name": "cross", "project_ids": [str(project.id)], "scopes": ["write:branches"]},
        headers=headers,
    )
    assert minted_into_project.status_code == 404, minted_into_project.text

    db_session.expire_all()
    untouched = db_session.get(ApiKey, victim_key)
    assert untouched is not None
    assert untouched.scopes == ["write:branches"] and untouched.revoked_at is None

    # Their own tenant's keys, a user's or a service account's, still work for
    # them, and the system admin keeps the cross-tenant view.
    own = client.patch(
        f"/api/api-keys/{own_key}/scopes", json={"scopes": ["read:projects"]}, headers=headers
    )
    assert own.status_code == 200, own.text
    account = create_service_account(
        db_session,
        name=f"sa-{uuid.uuid4().hex[:8]}",
        description=None,
        created_by=tenant_admin.id,
        tenant_id=provisioned_tenant.id,
    )
    account_key = issue_api_key(
        db_session,
        name="sa-key",
        created_by=tenant_admin.id,
        service_account_id=account.id,
        tenant_id=provisioned_tenant.id,
        scopes=[],
    )
    db_session.commit()
    listed = client.get("/api/api-keys", headers=headers)
    assert str(account_key.id) in {row["id"] for row in listed.json()}
    own_account_key = client.patch(
        f"/api/api-keys/{account_key.id}/scopes",
        json={"scopes": ["read:projects"]},
        headers=headers,
    )
    assert own_account_key.status_code == 200, own_account_key.text
    everything = client.get("/api/api-keys", headers=_bearer(_token_for(admin_user)))
    assert str(victim_key) in {row["id"] for row in everything.json()}
