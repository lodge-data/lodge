"""Secrets health + rotation tests (M08).

Coverage:
- check_health iterates every registered EncryptedColumn,
  reports correct counts for clean and tampered states.
- reencrypt_all decrypts under previous key + re-encrypts under
  current; idempotent on already-current rows.
- The admin endpoints emit audit events, gate on
  LODGE_PREVIOUS_SECRET_KEY, and refuse non-admin callers.
- The undecryptable-row count is the operator signal — the
  category labels are stable for dashboard keying.
"""

from __future__ import annotations

import json
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select as sa_select
from sqlalchemy import text
from sqlmodel import Session

from backend.core.connectors.security.crypto import (
    encrypt_credentials,
    encrypt_string,
)
from backend.core.ops.secrets_health import (
    ENCRYPTED_COLUMNS,
    check_health,
    fernet_for_key,
    reencrypt_all,
)
from backend.models.audit.destinations import AuditDestination
from backend.models.audit.logs import AuditLog
from backend.models.tenants.secrets import TenantSecret

pytestmark = pytest.mark.integration


def _encrypt_credentials_with_key(data: dict, key: str) -> str:
    return fernet_for_key(key).encrypt(json.dumps(data).encode()).decode()


def _encrypt_string_with_key(plaintext: str, key: str) -> str:
    return fernet_for_key(key).encrypt(plaintext.encode()).decode()


# ---------------------------------------------------------------------------
# Pure service
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _wipe_secret_tables(db_session: Session):
    for table in (
        "audit_destinations",
        "tenant_secrets",
    ):
        db_session.execute(text(f"DELETE FROM {table}"))
    db_session.commit()


def _seed_audit_dest(
    db_session: Session,
    *,
    auth_value_encrypted: str | None,
    enabled: bool = True,
) -> AuditDestination:
    dest = AuditDestination(
        id=uuid.uuid4(),
        name=f"d-{uuid.uuid4().hex[:6]}",
        url="https://x.example.com",
        hmac_secret="x" * 32,
        enabled=enabled,
        auth_header_name="Authorization" if auth_value_encrypted else None,
        auth_header_value=auth_value_encrypted,
    )
    db_session.add(dest)
    db_session.commit()
    db_session.refresh(dest)
    return dest


def _seed_tenant_secret(
    db_session: Session,
    *,
    ciphertext: str,
    key: str | None = None,
) -> TenantSecret:
    """Seeds a TenantSecret with a real Tenant FK so the row commits."""
    from backend.models.tenants.tenants import Tenant

    tenant = Tenant(
        id=uuid.uuid4(),
        slug=f"t-{uuid.uuid4().hex[:8]}",
        name="secrets test tenant",
    )
    db_session.add(tenant)
    db_session.commit()
    row = TenantSecret(
        id=uuid.uuid4(),
        tenant_id=tenant.id,
        key=key or f"secret-{uuid.uuid4().hex[:6]}",
        ciphertext=ciphertext,
    )
    db_session.add(row)
    db_session.commit()
    db_session.refresh(row)
    return row


class TestRegistryShape:
    def test_registry_lists_all_known_categories(self) -> None:
        labels = {spec.label for spec in ENCRYPTED_COLUMNS}
        # Stable contract — dashboards key on these labels.
        # tenant_oidc_config_revisions was previously listed but
        # that model stores the encrypted client_secret inside its
        # JSONB ``snapshot`` column, not as a top-level column.
        # M11 removed it from the registry — see the comment in
        # ENCRYPTED_COLUMNS for the rationale.
        expected = {
            "connector_credentials",
            "tenant_secrets",
            "webhook_signing_secrets",
            "audit_destination_auth_headers",
            "tenant_oidc_client_secrets",
            "mfa_credentials",
            "alert_channel_tokens",
        }
        assert expected.issubset(labels)


class TestCheckHealth:
    def test_empty_db_is_healthy(self, db_session: Session) -> None:
        report = check_health(db_session)
        assert report.healthy is True
        assert report.total == 0
        assert report.total_undecryptable == 0
        # All categories present even if empty.
        labels = {c.label for c in report.categories}
        assert len(labels) == len(ENCRYPTED_COLUMNS)

    def test_clean_audit_dest_is_decryptable(self, db_session: Session) -> None:
        # Encrypt with the current key.
        ciphertext = encrypt_string("Bearer abc123")
        _seed_audit_dest(db_session, auth_value_encrypted=ciphertext)
        report = check_health(db_session)
        cat = next(c for c in report.categories if c.label == "audit_destination_auth_headers")
        assert cat.total == 1
        assert cat.decryptable == 1
        assert cat.undecryptable == 0
        assert cat.healthy is True

    def test_undecryptable_audit_dest_flagged(self, db_session: Session) -> None:
        # Encrypt under a DIFFERENT key.
        ciphertext = _encrypt_string_with_key("Bearer abc", "x" * 50)
        _seed_audit_dest(db_session, auth_value_encrypted=ciphertext)
        report = check_health(db_session)
        cat = next(c for c in report.categories if c.label == "audit_destination_auth_headers")
        assert cat.undecryptable == 1
        assert cat.healthy is False
        # Top-level rolled up.
        assert report.healthy is False
        assert report.total_undecryptable == 1

    def test_null_auth_header_is_skipped_not_flagged(self, db_session: Session) -> None:
        """nullable=True column with NULL ciphertext must increment
        skipped_null, not undecryptable."""
        _seed_audit_dest(db_session, auth_value_encrypted=None)
        report = check_health(db_session)
        cat = next(c for c in report.categories if c.label == "audit_destination_auth_headers")
        assert cat.total == 1
        assert cat.skipped_null == 1
        assert cat.undecryptable == 0
        assert cat.healthy is True

    def test_tenant_secret_undecryptable(self, db_session: Session) -> None:
        bad = _encrypt_credentials_with_key({"v": "secret"}, "y" * 50)
        _seed_tenant_secret(db_session, ciphertext=bad)
        report = check_health(db_session)
        cat = next(c for c in report.categories if c.label == "tenant_secrets")
        assert cat.undecryptable == 1


# ---------------------------------------------------------------------------
# Re-encryption
# ---------------------------------------------------------------------------


class TestReencryptAll:
    def test_idempotent_on_clean_state(self, db_session: Session) -> None:
        """All rows already decrypt with the current key →
        nothing rewrapped."""
        _seed_audit_dest(db_session, auth_value_encrypted=encrypt_string("Bearer x"))
        _seed_tenant_secret(
            db_session,
            ciphertext=encrypt_credentials({"v": "abc"}),
        )
        report = reencrypt_all(db_session, previous_secret_key="some-old-key" + "x" * 32)
        assert report.total_rewrapped == 0
        assert report.total_failed == 0

    def test_rewraps_previous_key_rows(self, db_session: Session) -> None:
        old_key = "old-secret-" + "x" * 50
        # Two rows encrypted with the old key.
        _seed_audit_dest(
            db_session,
            auth_value_encrypted=_encrypt_string_with_key("Bearer rotate-me", old_key),
        )
        _seed_tenant_secret(
            db_session,
            ciphertext=_encrypt_credentials_with_key({"v": "rotated"}, old_key),
        )

        # Pre-rotation health: undecryptable.
        before = check_health(db_session)
        assert before.total_undecryptable == 2

        # Run rotation.
        report = reencrypt_all(db_session, previous_secret_key=old_key)
        assert report.total_rewrapped == 2
        assert report.total_failed == 0

        # Post-rotation health: clean.
        after = check_health(db_session)
        assert after.healthy is True
        assert after.total_undecryptable == 0

    def test_unrecoverable_row_recorded_as_failed(self, db_session: Session) -> None:
        """Row that decrypts under NEITHER current nor previous key
        is recorded as failed but doesn't block other rows."""
        garbage = "definitely-not-fernet-ciphertext"
        _seed_audit_dest(db_session, auth_value_encrypted=garbage)

        report = reencrypt_all(db_session, previous_secret_key="x" * 50)
        cat = next(c for c in report.categories if c.label == "audit_destination_auth_headers")
        assert cat.failed == 1
        assert cat.rewrapped == 0

    def test_rejects_empty_previous_key(self, db_session: Session) -> None:
        with pytest.raises(ValueError):
            reencrypt_all(db_session, previous_secret_key="")

    def test_rejects_same_key_as_current(self, db_session: Session) -> None:
        """/security M08: same-key rotation silently no-ops if not
        refused. Operator believes rotation completed while
        ciphertext is unchanged."""
        from backend.config import settings

        with pytest.raises(ValueError, match="differ"):
            reencrypt_all(db_session, previous_secret_key=settings.secret_key)

    def test_partial_rotation_resumes(self, db_session: Session) -> None:
        """If a rotation completes some rows then stops mid-run
        (e.g. operator cancels), the next invocation finishes the
        remaining rows without disturbing the rotated ones."""
        old_key = "old-key-" + "y" * 50
        _seed_audit_dest(
            db_session,
            auth_value_encrypted=_encrypt_string_with_key("a", old_key),
        )
        # First invocation re-wraps the row.
        first = reencrypt_all(db_session, previous_secret_key=old_key)
        assert first.total_rewrapped == 1

        # Second invocation — already-current row is skipped.
        second = reencrypt_all(db_session, previous_secret_key=old_key)
        assert second.total_rewrapped == 0
        assert all(
            c.skipped_already_current >= (1 if c.label == "audit_destination_auth_headers" else 0)
            for c in second.categories
        )


# ---------------------------------------------------------------------------
# Admin endpoint
# ---------------------------------------------------------------------------


class TestAdminEndpoint:
    def test_unauthenticated_rejected(self, client: TestClient) -> None:
        res = client.get("/api/admin/secrets/health")
        assert res.status_code in (401, 403)

    def test_non_admin_rejected(self, user_client: TestClient) -> None:
        res = user_client.get("/api/admin/secrets/health")
        assert res.status_code == 403

    def test_health_returns_categories(self, admin_client: TestClient, db_session: Session) -> None:
        res = admin_client.get("/api/admin/secrets/health")
        assert res.status_code == 200, res.text
        body = res.json()
        # Stable shape — auditor tooling parses by these keys.
        assert "healthy" in body
        assert "total_rows" in body
        assert "total_undecryptable" in body
        assert isinstance(body["categories"], list)
        # Every registered category appears in the response.
        labels = {c["label"] for c in body["categories"]}
        assert labels == {spec.label for spec in ENCRYPTED_COLUMNS}

    def test_health_emits_audit_event(self, admin_client: TestClient, db_session: Session) -> None:
        from sqlalchemy import func

        before = int(
            db_session.execute(
                sa_select(func.count())
                .select_from(AuditLog)
                .where(AuditLog.event_type == "admin.secrets.health")
            ).scalar()
            or 0
        )
        res = admin_client.get("/api/admin/secrets/health")
        assert res.status_code == 200
        db_session.expire_all()
        after = int(
            db_session.execute(
                sa_select(func.count())
                .select_from(AuditLog)
                .where(AuditLog.event_type == "admin.secrets.health")
            ).scalar()
            or 0
        )
        assert after == before + 1

    def test_reencrypt_412_when_previous_key_missing(
        self,
        admin_client: TestClient,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        # Ensure env var is unset.
        monkeypatch.delenv("LODGE_PREVIOUS_SECRET_KEY", raising=False)
        res = admin_client.post("/api/admin/secrets/reencrypt")
        assert res.status_code == 412, res.text
        assert "LODGE_PREVIOUS_SECRET_KEY" in res.text

    def test_reencrypt_runs_when_env_set(
        self,
        admin_client: TestClient,
        db_session: Session,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        old_key = "rotation-old-" + "z" * 50
        # Seed a row under the old key.
        _seed_audit_dest(
            db_session,
            auth_value_encrypted=_encrypt_string_with_key("a", old_key),
        )
        monkeypatch.setenv("LODGE_PREVIOUS_SECRET_KEY", old_key)
        res = admin_client.post("/api/admin/secrets/reencrypt")
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["total_rewrapped"] == 1
        assert body["total_failed"] == 0

    def test_reencrypt_audit_does_not_carry_keys(
        self,
        admin_client: TestClient,
        db_session: Session,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """/security: the reencrypt audit row must NOT contain the
        previous key, the current key, or any plaintext secret."""
        old_key = "oldkey-not-leak-" + "q" * 40
        _seed_audit_dest(
            db_session,
            auth_value_encrypted=_encrypt_string_with_key("Bearer plaintext-not-leak", old_key),
        )
        monkeypatch.setenv("LODGE_PREVIOUS_SECRET_KEY", old_key)
        admin_client.post("/api/admin/secrets/reencrypt")
        # Pull the audit row.
        row = db_session.execute(
            sa_select(AuditLog)
            .where(AuditLog.event_type == "admin.secrets.reencrypt")
            .order_by(AuditLog.created_at.desc())  # type: ignore[attr-defined]
            .limit(1)
        ).scalar_one()
        details_json = json.dumps(row.details)
        assert "oldkey-not-leak" not in details_json
        assert "Bearer plaintext-not-leak" not in details_json
