"""Tests for the alerting service."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.models.communications.alert_channels import (
    SEVERITY_CRITICAL,
    SEVERITY_INFO,
    AlertChannel,
)
from backend.modules.alerting.service import (
    AlertChannelError,
    build_payload,
    compute_fingerprint,
    create_channel,
    decrypt_token,
    delete_channel,
    encrypt_token,
    list_channels,
    update_channel,
)
from backend.tests.unit.operations.alerting_service_test_helpers import NOW

pytestmark = pytest.mark.integration


class TestEncryption:
    def test_roundtrip_preserves_token(self) -> None:
        token = "sentinel-string-should-not-appear-in-repr"
        encrypted = encrypt_token(token)
        assert token not in encrypted  # ciphertext only
        assert decrypt_token(encrypted) == token


class TestCreateChannel:
    def test_create_with_minimum_fields(self, db_session: Session) -> None:
        row = create_channel(
            db_session,
            name="pagerduty-probe",
            url="https://events.pagerduty.com/v2/enqueue",
        )
        db_session.commit()
        assert row.name == "pagerduty-probe"
        assert row.enabled is True
        assert row.min_severity == SEVERITY_INFO
        assert row.auth_token_encrypted is None

    def test_create_with_auth_token_encrypts_at_rest(self, db_session: Session) -> None:
        row = create_channel(
            db_session,
            name="bearer-probe",
            url="https://hooks.example.com/alerts",
            auth_token="sentinel-token-should-not-appear-in-repr",
            auth_header_name="Authorization",
        )
        db_session.commit()
        assert row.auth_token_encrypted is not None
        # Ciphertext must not contain the plaintext.
        assert "sentinel-token-should-not-appear-in-repr" not in row.auth_token_encrypted
        # Roundtrip through the encryption helper recovers it.
        assert decrypt_token(row.auth_token_encrypted) == "sentinel-token-should-not-appear-in-repr"

    def test_rejects_empty_name(self, db_session: Session) -> None:
        with pytest.raises(AlertChannelError):
            create_channel(
                db_session,
                name="   ",
                url="https://example.com/hook",
            )

    def test_rejects_private_ip_url_ssrf(self, db_session: Session) -> None:
        with pytest.raises(AlertChannelError):
            create_channel(
                db_session,
                name="ssrf-probe",
                url="http://169.254.169.254/latest/meta-data/",
            )

    def test_rejects_loopback_url(self, db_session: Session) -> None:
        with pytest.raises(AlertChannelError):
            create_channel(
                db_session,
                name="loopback-probe",
                url="http://127.0.0.1:8080/hook",
            )

    def test_rejects_unknown_severity(self, db_session: Session) -> None:
        with pytest.raises(AlertChannelError):
            create_channel(
                db_session,
                name="bad-severity",
                url="https://hooks.example.com/x",
                min_severity="catastrophic",
            )

    def test_rejects_control_chars_in_url(self, db_session: Session) -> None:
        """CR/LF in a URL could enable header injection on some
        receivers. Reject at the write boundary."""
        with pytest.raises(AlertChannelError):
            create_channel(
                db_session,
                name="crlf",
                url="https://hooks.example.com/x\r\nX-Evil: 1",
            )


class TestUpdateChannel:
    def test_update_name_and_enabled(self, db_session: Session) -> None:
        row = create_channel(db_session, name="update-probe", url="https://hooks.example.com/u")
        db_session.commit()
        updated = update_channel(db_session, row.id, name="renamed", enabled=False)
        db_session.commit()
        assert updated.name == "renamed"
        assert updated.enabled is False

    def test_auth_token_three_state_unset_leaves_token(self, db_session: Session) -> None:
        row = create_channel(
            db_session,
            name="token-3state",
            url="https://hooks.example.com/x",
            auth_token="original-secret",
        )
        db_session.commit()
        # Update without touching auth_token - stored token stays.
        update_channel(db_session, row.id, name="renamed-without-token-touch")
        db_session.commit()
        db_session.refresh(row)
        assert decrypt_token(row.auth_token_encrypted) == "original-secret"

    def test_auth_token_none_clears_stored(self, db_session: Session) -> None:
        row = create_channel(
            db_session,
            name="clear-probe",
            url="https://hooks.example.com/x",
            auth_token="to-be-cleared",
        )
        db_session.commit()
        update_channel(db_session, row.id, auth_token=None)
        db_session.commit()
        db_session.refresh(row)
        assert row.auth_token_encrypted is None

    def test_auth_token_string_rotates(self, db_session: Session) -> None:
        row = create_channel(
            db_session,
            name="rotate-probe",
            url="https://hooks.example.com/x",
            auth_token="old-secret",
        )
        db_session.commit()
        update_channel(db_session, row.id, auth_token="new-secret")
        db_session.commit()
        db_session.refresh(row)
        assert decrypt_token(row.auth_token_encrypted) == "new-secret"


class TestComputeFingerprint:
    def test_same_error_same_fingerprint(self) -> None:
        fp1 = compute_fingerprint("notifications_dispatch_2m", "boom")
        fp2 = compute_fingerprint("notifications_dispatch_2m", "boom")
        assert fp1 == fp2

    def test_different_error_different_fingerprint(self) -> None:
        fp1 = compute_fingerprint("probe", "error A")
        fp2 = compute_fingerprint("probe", "error B")
        assert fp1 != fp2

    def test_different_task_different_fingerprint(self) -> None:
        fp1 = compute_fingerprint("task-a", "same error")
        fp2 = compute_fingerprint("task-b", "same error")
        assert fp1 != fp2

    def test_none_error_gets_stable_token(self) -> None:
        fp1 = compute_fingerprint("probe", None)
        fp2 = compute_fingerprint("probe", "")
        # None and empty both hash the empty byte string - same
        # fingerprint intentionally (operational impact is
        # equivalent).
        assert fp1 == fp2


class TestBuildPayload:
    def test_has_canonical_fields(self) -> None:
        payload = build_payload(
            severity=SEVERITY_CRITICAL,
            title="t",
            message="m",
            fingerprint="f",
            emitted_at=NOW,
        )
        for k in (
            "severity",
            "title",
            "message",
            "fingerprint",
            "emitted_at",
            "source",
            "details",
        ):
            assert k in payload
        assert payload["source"] == "lodge"


class TestListAndDelete:
    def test_list_orders_by_name(self, db_session: Session) -> None:
        create_channel(db_session, name="z-last", url="https://x.com/z")
        create_channel(db_session, name="a-first", url="https://x.com/a")
        db_session.commit()
        rows = list_channels(db_session)
        names = [r.name for r in rows if r.name.endswith(("-last", "-first"))]
        assert names[:2] == ["a-first", "z-last"]

    def test_list_channels_is_tenant_scoped(self, db_session: Session) -> None:
        tenant_a = uuid.uuid4()
        tenant_b = uuid.uuid4()
        create_channel(db_session, name="tenant-a", url="https://x.com/a", tenant_id=tenant_a)
        create_channel(db_session, name="tenant-b", url="https://x.com/b", tenant_id=tenant_b)
        db_session.commit()

        rows = list_channels(db_session, tenant_id=tenant_a)
        assert {r.name for r in rows} == {"tenant-a"}

    def test_delete_removes_row(self, db_session: Session) -> None:
        row = create_channel(db_session, name="delete-probe", url="https://x.com/d")
        db_session.commit()
        delete_channel(db_session, row.id)
        db_session.commit()
        assert db_session.get(AlertChannel, row.id) is None

    def test_delete_missing_raises(self, db_session: Session) -> None:
        with pytest.raises(AlertChannelError):
            delete_channel(db_session, uuid.uuid4())
