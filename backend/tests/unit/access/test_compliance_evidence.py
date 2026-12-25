"""Unit tests for the SOC2 evidence aggregator."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.enterprise.compliance.evidence import (
    _audit_entry_count_by_type,
    _collect_auth,
    _collect_encryption,
    _collect_observability,
    _collect_retention,
    collect_evidence,
)
from backend.models.operations.retention_policies import RetentionPolicy

pytestmark = pytest.mark.unit


class TestEvidenceShape:
    def test_to_dict_shape_stable(self, db_session: Session) -> None:
        """Auditor tooling depends on the field set. A
        regression that drops/renames a field breaks every
        consumer. Asserting the full shape here pins the
        contract — a deliberate change here is a breaking
        change worth flagging in review."""
        evidence = collect_evidence(db_session)
        body = evidence.to_dict()
        assert set(body.keys()) == {
            "collected_at",
            "audit_chain",
            "retention",
            "object_storage",
            "secrets",
            "auth",
            "observability",
        }
        assert set(body["audit_chain"].keys()) == {
            "status",
            "total_rows",
            "verified",
            "verified_rows",
            "first_tamper_id",
            "first_tamper_reason",
        }
        # ``status`` is one of three values — ``error`` would
        # indicate the verifier crashed (distinct from
        # ``tampered``).
        assert body["audit_chain"]["status"] in {"verified", "tampered", "error"}
        assert set(body["retention"].keys()) == {
            "policy_count",
            "enabled_count",
            "scheduled_task_enabled",
            "last_applied_at",
        }
        # Object storage encryption is scoped to its own key
        # so an auditor can't read ``encryption: true`` and
        # conclude every layer is encrypted.
        assert set(body["object_storage"].keys()) == {"encrypted"}
        assert set(body["secrets"].keys()) == {
            "webhook_secrets_encrypted",
            "api_key_hashing",
        }
        # Usage-based auth counts, not feature flags that are
        # always True.
        assert set(body["auth"].keys()) == {
            "oidc_enabled",
            "saml_enabled",
            "scim_enabled",
            "api_key_active_count",
            "service_account_count",
        }
        assert set(body["observability"].keys()) == {
            "metrics_enabled",
            "sentry_configured",
            "otel_enabled",
        }

    def test_collected_at_is_iso_utc(self, db_session: Session) -> None:
        evidence = collect_evidence(db_session)
        body = evidence.to_dict()
        # ISO-8601 with timezone → ends in +00:00 or Z.
        assert body["collected_at"].endswith("+00:00") or body["collected_at"].endswith("Z")


class TestRetentionEvidence:
    def test_counts_policies(self, db_session: Session) -> None:
        actor = uuid.uuid4()
        # Seed 2 enabled, 1 disabled.
        db_session.add(
            RetentionPolicy(
                asset_kind="document",
                archive_after_days=30,
                enabled=True,
                created_by=actor,
            )
        )
        db_session.add(
            RetentionPolicy(
                asset_kind="entity",
                archive_after_days=30,
                enabled=True,
                created_by=actor,
            )
        )
        db_session.add(
            RetentionPolicy(
                asset_kind="datatable",
                archive_after_days=30,
                enabled=False,
                created_by=actor,
            )
        )
        db_session.commit()
        ev = _collect_retention(db_session)
        assert ev.policy_count == 3
        assert ev.enabled_count == 2
        # last_applied_at is None when no enabled policy has run
        assert ev.last_applied_at is None

    def test_last_applied_max_of_enabled(self, db_session: Session) -> None:
        """`last_applied_at` is the max across *enabled*
        policies — a disabled policy's stale last_applied must
        not dominate the max (would tell an auditor "retention
        ran recently" when it actually hasn't)."""
        from datetime import datetime, timedelta, timezone  # noqa: F401

        actor = uuid.uuid4()
        now = datetime.now(timezone.utc)
        disabled_recent = RetentionPolicy(
            asset_kind="document",
            archive_after_days=30,
            enabled=False,
            created_by=actor,
            last_applied_at=now,
        )
        enabled_stale = RetentionPolicy(
            asset_kind="entity",
            archive_after_days=30,
            enabled=True,
            created_by=actor,
            last_applied_at=now - timedelta(days=7),
        )
        db_session.add(disabled_recent)
        db_session.add(enabled_stale)
        db_session.commit()
        ev = _collect_retention(db_session)
        # Max across enabled only → returns the stale one.
        assert ev.last_applied_at is not None
        # Postgres returns naive timestamps on a TIMESTAMPTZ
        # column in some driver paths; normalize before the
        # compare to avoid mixing tz-aware + naive.
        stale_ts = ev.last_applied_at
        if stale_ts.tzinfo is None:
            stale_ts = stale_ts.replace(tzinfo=timezone.utc)
        assert stale_ts < now - timedelta(days=1)


class TestSettingsBasedEvidence:
    def test_encryption_reflects_key_presence(self) -> None:
        from unittest.mock import patch

        with patch("backend.enterprise.compliance.evidence.settings") as s:
            s.object_storage_encryption_key = ""
            assert _collect_encryption().object_storage_encrypted is False
            s.object_storage_encryption_key = "present"
            assert _collect_encryption().object_storage_encrypted is True

    def test_encryption_ignores_whitespace(self) -> None:
        """Operator who left the default placeholder as
        whitespace should NOT be reported as encrypted — that
        would mislead an auditor."""
        from unittest.mock import patch

        with patch("backend.enterprise.compliance.evidence.settings") as s:
            s.object_storage_encryption_key = "   "
            assert _collect_encryption().object_storage_encrypted is False

    def test_observability_reflects_settings(self) -> None:
        from unittest.mock import patch

        with patch("backend.enterprise.compliance.evidence.settings") as s:
            s.metrics_enabled = True
            s.sentry_dsn = "https://example.com/sentry"
            s.otel_enabled = False
            ev = _collect_observability()
            assert ev.metrics_enabled is True
            assert ev.sentry_configured is True
            assert ev.otel_enabled is False

    def test_auth_reflects_enterprise_sso_and_scim(
        self,
        db_session: Session,
    ) -> None:
        from unittest.mock import patch

        with patch("backend.enterprise.compliance.evidence.settings") as s:
            s.oidc_enabled = False
            s.saml_enabled = True
            s.scim_auth_token = "configured"
            ev = _collect_auth(db_session)

        assert ev.oidc_enabled is False
        assert ev.saml_enabled is True
        assert ev.scim_enabled is True


class TestAuditChainInEvidence:
    def test_chain_verified_true_on_clean_chain(self, db_session: Session) -> None:
        """A clean test DB may have zero or some audit rows
        (from fixture setup). Either way the chain must verify
        since the audit hash chain's record_event always writes with a
        correct hash."""
        ev = collect_evidence(db_session)
        assert ev.audit_chain.verified is True
        assert ev.audit_chain.status == "verified"
        assert ev.audit_chain.first_tamper_id is None

    def test_verifier_crash_reports_error_status(self, db_session: Session) -> None:
        """If ``verify_chain`` itself crashes (corrupt row,
        bug, etc.), the evidence must report ``status=error``
        — distinct from ``tampered``. An auditor needs to
        know "verifier unable to check" vs "chain confirmed
        broken": the two have very different remediation
        paths."""
        from unittest.mock import patch

        with patch(
            "backend.core.ops.audit_chain.verify_chain",
            side_effect=RuntimeError("simulated verifier crash"),
        ):
            ev = collect_evidence(db_session)
        assert ev.audit_chain.status == "error"
        assert ev.audit_chain.verified is False
        # No exception text leaks into the reason — the
        # auditor gets a pointer to server logs.
        assert "RuntimeError" not in (ev.audit_chain.first_tamper_reason or "")
        assert "simulated" not in (ev.audit_chain.first_tamper_reason or "")


class TestAuditEntryCountByType:
    def test_groups_by_type(self, db_session: Session) -> None:
        """Helper used by future markdown renderers. Just
        confirm it returns a dict keyed on event_type. The
        test DB may have seeded events from fixtures; we only
        check shape."""
        result = _audit_entry_count_by_type(db_session)
        assert isinstance(result, dict)
        for k, v in result.items():
            assert isinstance(k, str)
            assert isinstance(v, int)
            assert v >= 0
