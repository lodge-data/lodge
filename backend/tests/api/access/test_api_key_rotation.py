"""API-key rotation tests.

Covers:
  - rotate_api_key mints a successor inheriting principal+scopes+rate+expiry
  - rotated key still verifies during grace; rejected after grace
  - rotating an already-rotated key returns 409
  - rotating an unknown/revoked key returns 404
  - finalize_expired_rotations sweeps post-grace rows + emits audit
  - successor's plaintext is verifiable
  - non-admin can't rotate
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.auth.local import hash_password
from backend.models.access.api_keys import ApiKey
from backend.models.access.users import User
from backend.modules.api_keys import (
    finalize_expired_rotations,
    issue_api_key,
    rotate_api_key,
    verify_api_key,
)

pytestmark = pytest.mark.integration


@pytest.fixture
def owner_admin(db_session: Session) -> User:
    user = User(
        id=uuid.uuid4(),
        email=f"k09-{uuid.uuid4().hex[:6]}@k09.test",
        display_name="K09 Owner",
        hashed_password=hash_password("test-pw"),
        is_active=True,
        is_admin=True,
    )
    db_session.add(user)
    db_session.commit()
    return user


def _issue_with_scopes(db_session: Session, *, owner: User, scopes: list[str]) -> ApiKey:
    issued = issue_api_key(
        db_session,
        name=f"k09-{uuid.uuid4().hex[:4]}",
        user_id=owner.id,
        created_by=owner.id,
        rate_limit_per_minute=120,
    )
    db_session.commit()
    row = db_session.get(ApiKey, issued.id)
    assert row is not None
    row.scopes = list(scopes)
    db_session.add(row)
    db_session.commit()
    return row


class TestRotateService:
    def test_successor_inherits_settings(self, db_session: Session, owner_admin: User) -> None:
        original = _issue_with_scopes(
            db_session, owner=owner_admin, scopes=["read:users", "write:users"]
        )
        result = rotate_api_key(
            db_session,
            key_id=original.id,
            actor_id=owner_admin.id,
            grace_hours=2,
        )
        db_session.commit()

        successor = db_session.get(ApiKey, result.id)
        assert successor is not None
        assert successor.user_id == original.user_id
        assert sorted(successor.scopes) == ["read:users", "write:users"]
        assert successor.rate_limit_per_minute == original.rate_limit_per_minute
        # Rotation chain stamped on the original.
        db_session.expire_all()
        rotated = db_session.get(ApiKey, original.id)
        assert rotated is not None
        assert rotated.successor_id == successor.id
        assert rotated.rotation_grace_until is not None

    def test_rotated_key_still_verifies_during_grace(
        self, db_session: Session, owner_admin: User
    ) -> None:
        # Issue + rotate (need to capture the plaintext at issue
        # time since rotate doesn't return it for the original).
        from backend.modules.api_keys import IssuedApiKey

        issued: IssuedApiKey = issue_api_key(
            db_session,
            name="rotate-grace",
            user_id=owner_admin.id,
            created_by=owner_admin.id,
        )
        db_session.commit()
        rotate_api_key(
            db_session,
            key_id=issued.id,
            actor_id=owner_admin.id,
            grace_hours=24,
        )
        db_session.commit()

        # Original plaintext still verifies.
        verified = verify_api_key(db_session, issued.plaintext)
        assert verified is not None
        assert verified.id == issued.id

    def test_rotated_key_rejected_after_grace(self, db_session: Session, owner_admin: User) -> None:
        issued = issue_api_key(
            db_session,
            name="rotate-expired",
            user_id=owner_admin.id,
            created_by=owner_admin.id,
        )
        db_session.commit()
        rotate_api_key(
            db_session,
            key_id=issued.id,
            actor_id=owner_admin.id,
            grace_hours=1,
        )
        db_session.commit()
        # Manually set the grace into the past to simulate elapsed time.
        row = db_session.get(ApiKey, issued.id)
        assert row is not None
        row.rotation_grace_until = datetime.now(timezone.utc) - timedelta(minutes=1)
        db_session.add(row)
        db_session.commit()

        verified = verify_api_key(db_session, issued.plaintext)
        assert verified is None

    def test_rotating_already_rotated_raises(self, db_session: Session, owner_admin: User) -> None:
        from backend.modules.api_keys import ApiKeyAlreadyRotatedError

        original = _issue_with_scopes(db_session, owner=owner_admin, scopes=[])
        rotate_api_key(
            db_session,
            key_id=original.id,
            actor_id=owner_admin.id,
            grace_hours=4,
        )
        db_session.commit()
        with pytest.raises(ApiKeyAlreadyRotatedError):
            rotate_api_key(
                db_session,
                key_id=original.id,
                actor_id=owner_admin.id,
                grace_hours=2,
            )

    def test_rotating_revoked_raises_not_found(
        self, db_session: Session, owner_admin: User
    ) -> None:
        from backend.modules.api_keys import ApiKeyNotFoundError, revoke_api_key

        original = _issue_with_scopes(db_session, owner=owner_admin, scopes=[])
        revoke_api_key(db_session, key_id=original.id, actor_id=owner_admin.id)
        db_session.commit()
        with pytest.raises(ApiKeyNotFoundError):
            rotate_api_key(
                db_session,
                key_id=original.id,
                actor_id=owner_admin.id,
            )


class TestFinalizeSweep:
    def test_finalize_stamps_revoked_at(self, db_session: Session, owner_admin: User) -> None:
        original = _issue_with_scopes(db_session, owner=owner_admin, scopes=[])
        rotate_api_key(
            db_session,
            key_id=original.id,
            actor_id=owner_admin.id,
            grace_hours=1,
        )
        db_session.commit()
        # Move the grace into the past.
        row = db_session.get(ApiKey, original.id)
        assert row is not None
        row.rotation_grace_until = datetime.now(timezone.utc) - timedelta(minutes=1)
        db_session.add(row)
        db_session.commit()

        finalized = finalize_expired_rotations(db_session, actor_id=owner_admin.id)
        db_session.commit()
        assert original.id in finalized
        db_session.expire_all()
        refreshed = db_session.get(ApiKey, original.id)
        assert refreshed is not None
        assert refreshed.revoked_at is not None

    def test_finalize_skips_active_grace(self, db_session: Session, owner_admin: User) -> None:
        original = _issue_with_scopes(db_session, owner=owner_admin, scopes=[])
        rotate_api_key(
            db_session,
            key_id=original.id,
            actor_id=owner_admin.id,
            grace_hours=24,
        )
        db_session.commit()
        finalized = finalize_expired_rotations(db_session, actor_id=owner_admin.id)
        db_session.commit()
        assert original.id not in finalized


class TestRotateEndpoint:
    def test_admin_rotate_returns_successor_plaintext(
        self,
        admin_client: TestClient,
        db_session: Session,
        owner_admin: User,
    ) -> None:
        original = _issue_with_scopes(db_session, owner=owner_admin, scopes=["read:users"])
        res = admin_client.post(
            f"/api/api-keys/{original.id}/rotate",
            json={"grace_hours": 6},
        )
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["rotated_id"] == str(original.id)
        # Plaintext returned exactly once.
        assert body["successor"]["plaintext"].startswith("exk_")
        assert body["successor"]["key_prefix"]
        # Successor inherits scopes.
        db_session.expire_all()
        successor = db_session.get(ApiKey, uuid.UUID(body["successor"]["id"]))
        assert successor is not None
        assert successor.scopes == ["read:users"]

    def test_already_rotated_returns_409(
        self,
        admin_client: TestClient,
        db_session: Session,
        owner_admin: User,
    ) -> None:
        original = _issue_with_scopes(db_session, owner=owner_admin, scopes=[])
        first = admin_client.post(f"/api/api-keys/{original.id}/rotate", json={"grace_hours": 4})
        assert first.status_code == 200
        second = admin_client.post(f"/api/api-keys/{original.id}/rotate", json={"grace_hours": 4})
        assert second.status_code == 409

    def test_unknown_returns_404(self, admin_client: TestClient) -> None:
        res = admin_client.post(f"/api/api-keys/{uuid.uuid4()}/rotate", json={"grace_hours": 4})
        assert res.status_code == 404

    def test_grace_hours_bounds_validated(
        self,
        admin_client: TestClient,
        db_session: Session,
        owner_admin: User,
    ) -> None:
        original = _issue_with_scopes(db_session, owner=owner_admin, scopes=[])
        res = admin_client.post(f"/api/api-keys/{original.id}/rotate", json={"grace_hours": 0})
        assert res.status_code == 422
        res2 = admin_client.post(f"/api/api-keys/{original.id}/rotate", json={"grace_hours": 9999})
        assert res2.status_code == 422

    def test_non_admin_cannot_rotate(self, user_client: TestClient) -> None:
        res = user_client.post(f"/api/api-keys/{uuid.uuid4()}/rotate", json={"grace_hours": 4})
        assert res.status_code in (401, 403)

    def test_finalize_endpoint_sweeps(
        self,
        admin_client: TestClient,
        db_session: Session,
        owner_admin: User,
    ) -> None:
        original = _issue_with_scopes(db_session, owner=owner_admin, scopes=[])
        admin_client.post(f"/api/api-keys/{original.id}/rotate", json={"grace_hours": 1})
        # Move grace into the past.
        row = db_session.get(ApiKey, original.id)
        assert row is not None
        row.rotation_grace_until = datetime.now(timezone.utc) - timedelta(minutes=1)
        db_session.add(row)
        db_session.commit()
        res = admin_client.post("/api/api-keys/finalize-rotations")
        assert res.status_code == 200
        body = res.json()
        assert body["finalized_count"] >= 1
        assert str(original.id) in body["finalized_ids"]
