"""Unit tests for the tenant-secrets service (PR 15.5)."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlmodel import Session

from backend.models.tenants.secrets import TenantSecret
from backend.models.tenants.tenants import Tenant
from backend.modules.tenants.secrets import (
    InvalidSecretKeyError,
    InvalidSecretValueError,
    TenantNotWritableError,
    delete_secret,
    get_secret,
    list_secret_keys,
    set_secret,
)

pytestmark = pytest.mark.unit


def _make_tenant(session: Session, *, slug: str = "probe") -> Tenant:
    t = Tenant(name=slug, slug=slug)
    session.add(t)
    session.commit()
    return t


class TestSetSecret:
    def test_round_trip_encrypts_at_rest(self, db_session: Session, redis_client) -> None:  # noqa: ARG002
        t = _make_tenant(db_session, slug="rt")
        meta = set_secret(
            db_session,
            tenant_id=t.id,
            key="oidc.client_secret",
            value="hunter2-strong-passphrase",
        )
        db_session.commit()
        # Plaintext is NOT in the response payload — only metadata.
        assert meta.key == "oidc.client_secret"
        # Direct DB inspection: ciphertext must NOT contain the plaintext.
        row = db_session.get(TenantSecret, meta.id)
        assert row is not None
        assert "hunter2-strong-passphrase" not in row.ciphertext
        # ...and the plaintext round-trips through get_secret.
        assert (
            get_secret(db_session, tenant_id=t.id, key="oidc.client_secret")
            == "hunter2-strong-passphrase"
        )

    def test_rotation_replaces_value_and_actor(self, db_session: Session, redis_client) -> None:  # noqa: ARG002
        # Seed real users — created_by_user_id has an FK constraint
        # to ``users.id``, so synthetic UUIDs would FK-violate at
        # flush. Production callers go through parse_actor which
        # derives the id from an authenticated user row.
        from backend.core.auth.local import hash_password
        from backend.models.access.users import User

        u1 = User(
            email="rotator-1@test.local",
            display_name="r1",
            hashed_password=hash_password("x"),
        )
        u2 = User(
            email="rotator-2@test.local",
            display_name="r2",
            hashed_password=hash_password("x"),
        )
        db_session.add_all([u1, u2])
        db_session.commit()

        t = _make_tenant(db_session, slug="rotate")
        meta1 = set_secret(
            db_session,
            tenant_id=t.id,
            key="smtp.password",
            value="old-secret",
            actor_id=u1.id,
        )
        db_session.commit()
        meta2 = set_secret(
            db_session,
            tenant_id=t.id,
            key="smtp.password",
            value="new-secret",
            actor_id=u2.id,
        )
        db_session.commit()
        # Same row id (rotation = UPDATE, not INSERT).
        assert meta1.id == meta2.id
        # New rotator owns the credential now.
        assert meta2.created_by_user_id == u2.id
        # Plaintext is the new value.
        assert get_secret(db_session, tenant_id=t.id, key="smtp.password") == "new-secret"

    def test_soft_deleted_tenant_rejected(self, db_session: Session, redis_client) -> None:  # noqa: ARG002
        t = Tenant(
            name="ghost",
            slug="ghost",
            status="deleted",
            deleted_at=datetime.now(timezone.utc),
        )
        db_session.add(t)
        db_session.commit()
        with pytest.raises(TenantNotWritableError):
            set_secret(
                db_session,
                tenant_id=t.id,
                key="any.key",
                value="anything",
            )

    def test_unknown_tenant_rejected(self, db_session: Session, redis_client) -> None:  # noqa: ARG002
        with pytest.raises(TenantNotWritableError):
            set_secret(
                db_session,
                tenant_id=uuid.uuid4(),
                key="any.key",
                value="anything",
            )

    @pytest.mark.parametrize(
        "bad_key",
        [
            "BAD-NAME",  # uppercase + hyphen
            "trailing.",  # trailing dot
            "trailing_",  # trailing underscore
            ".leading",  # leading dot
            "double..dot",  # consecutive dots
            "",  # empty
            "a" * 129,  # over length
            "spaces inside",  # whitespace
            "../etc/passwd",  # path traversal attempt
        ],
    )
    def test_malformed_key_rejected(self, db_session: Session, redis_client, bad_key) -> None:  # noqa: ARG002
        t = _make_tenant(db_session, slug=f"badkey-{abs(hash(bad_key)) % 1000}")
        with pytest.raises(InvalidSecretKeyError):
            set_secret(
                db_session,
                tenant_id=t.id,
                key=bad_key,
                value="anything",
            )

    def test_empty_value_rejected(self, db_session: Session, redis_client) -> None:  # noqa: ARG002
        t = _make_tenant(db_session, slug="empty-val")
        with pytest.raises(InvalidSecretValueError):
            set_secret(
                db_session,
                tenant_id=t.id,
                key="any.key",
                value="",
            )

    def test_oversized_value_rejected(self, db_session: Session, redis_client) -> None:  # noqa: ARG002
        t = _make_tenant(db_session, slug="big-val")
        with pytest.raises(InvalidSecretValueError):
            set_secret(
                db_session,
                tenant_id=t.id,
                key="any.key",
                value="x" * 5000,
            )


class TestGetSecret:
    def test_missing_key_returns_none(self, db_session: Session, redis_client) -> None:  # noqa: ARG002
        t = _make_tenant(db_session, slug="get-missing")
        assert get_secret(db_session, tenant_id=t.id, key="never.set") is None

    def test_works_for_soft_deleted_tenant(self, db_session: Session, redis_client) -> None:  # noqa: ARG002
        # Read path stays open even after the tenant is soft-deleted —
        # an in-flight handshake may need to complete before the
        # parent is GC'd. set_secret rejects on the same row.
        t = _make_tenant(db_session, slug="reads-after-delete")
        set_secret(
            db_session,
            tenant_id=t.id,
            key="any.key",
            value="value",
        )
        db_session.commit()
        t.status = "deleted"
        t.deleted_at = datetime.now(timezone.utc)
        db_session.add(t)
        db_session.commit()
        assert get_secret(db_session, tenant_id=t.id, key="any.key") == "value"

    def test_corrupt_ciphertext_returns_none(self, db_session: Session, redis_client) -> None:  # noqa: ARG002
        # Corrupt rows fail closed — return None so the caller's
        # gating code (e.g. "if get_secret(...) is None: skip
        # external call") falls through safely instead of passing
        # garbage credentials downstream.
        t = _make_tenant(db_session, slug="corrupt-rt")
        bad = TenantSecret(
            tenant_id=t.id,
            key="bad.key",
            ciphertext="not-a-real-fernet-token",
        )
        db_session.add(bad)
        db_session.commit()
        assert get_secret(db_session, tenant_id=t.id, key="bad.key") is None

    def test_malformed_key_raises(self, db_session: Session, redis_client) -> None:  # noqa: ARG002
        # Unlike "missing key returns None", a malformed key is a
        # caller bug — fail loudly.
        t = _make_tenant(db_session, slug="loud-rt")
        with pytest.raises(InvalidSecretKeyError):
            get_secret(db_session, tenant_id=t.id, key="BAD-KEY")


class TestDeleteSecret:
    def test_existing_returns_true(self, db_session: Session, redis_client) -> None:  # noqa: ARG002
        t = _make_tenant(db_session, slug="del-exists")
        set_secret(
            db_session,
            tenant_id=t.id,
            key="del.key",
            value="value",
        )
        db_session.commit()
        assert delete_secret(db_session, tenant_id=t.id, key="del.key") is True
        db_session.commit()
        assert get_secret(db_session, tenant_id=t.id, key="del.key") is None

    def test_missing_returns_false_idempotent(self, db_session: Session, redis_client) -> None:  # noqa: ARG002
        t = _make_tenant(db_session, slug="del-missing")
        assert delete_secret(db_session, tenant_id=t.id, key="ghost.key") is False

    def test_malformed_key_raises(self, db_session: Session, redis_client) -> None:  # noqa: ARG002
        t = _make_tenant(db_session, slug="del-bad")
        with pytest.raises(InvalidSecretKeyError):
            delete_secret(db_session, tenant_id=t.id, key="BAD-KEY")


class TestListSecretKeys:
    def test_returns_metadata_no_ciphertext(self, db_session: Session, redis_client) -> None:  # noqa: ARG002
        t = _make_tenant(db_session, slug="list-meta")
        set_secret(db_session, tenant_id=t.id, key="a.b", value="v1")
        set_secret(db_session, tenant_id=t.id, key="x.y", value="v2")
        db_session.commit()
        rows = list_secret_keys(db_session, tenant_id=t.id)
        assert [r.key for r in rows] == ["a.b", "x.y"]
        # SecretMetadata dataclass has no ciphertext / plaintext field
        # at all — defense-in-depth against a future serializer that
        # might iterate dataclass fields.
        for r in rows:
            assert not hasattr(r, "ciphertext")
            assert not hasattr(r, "value")

    def test_empty_for_missing_tenant(self, db_session: Session, redis_client) -> None:  # noqa: ARG002
        assert list_secret_keys(db_session, tenant_id=uuid.uuid4()) == []

    def test_isolated_per_tenant(self, db_session: Session, redis_client) -> None:  # noqa: ARG002
        # Cross-tenant smuggling: list MUST NOT leak rows from a
        # sibling tenant.
        a = _make_tenant(db_session, slug="iso-a")
        b = _make_tenant(db_session, slug="iso-b")
        set_secret(db_session, tenant_id=a.id, key="only.a", value="v")
        set_secret(db_session, tenant_id=b.id, key="only.b", value="v")
        db_session.commit()
        a_keys = {r.key for r in list_secret_keys(db_session, tenant_id=a.id)}
        b_keys = {r.key for r in list_secret_keys(db_session, tenant_id=b.id)}
        assert a_keys == {"only.a"}
        assert b_keys == {"only.b"}


class TestCascade:
    def test_tenant_delete_cascades_to_secrets(self, db_session: Session, redis_client) -> None:  # noqa: ARG002
        # Hard-delete the tenant row (NOT soft-delete) and confirm
        # the FK CASCADE wipes its secrets. Service-level set_status
        # is soft-delete — for cascade semantics we test the actual
        # FK behavior here.
        t = _make_tenant(db_session, slug="cascade-host")
        set_secret(db_session, tenant_id=t.id, key="will.die", value="poof")
        db_session.commit()
        assert list_secret_keys(db_session, tenant_id=t.id)[0].key == "will.die"
        db_session.delete(t)
        db_session.commit()
        # Row must be gone via the CASCADE FK.
        assert list_secret_keys(db_session, tenant_id=t.id) == []
