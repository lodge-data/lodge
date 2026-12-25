"""Alert dispatch tests for routing, deduplication, and auth behavior."""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from sqlmodel import Session

from backend.models.communications.alert_channels import (
    SEVERITY_CRITICAL,
    SEVERITY_INFO,
    SEVERITY_WARNING,
    AlertChannel,
    AlertDelivery,
)
from backend.modules.alerting.service import create_channel, dispatch_alert
from backend.tests.unit.operations.alerting_service_test_helpers import NOW, FakePoster

pytestmark = pytest.mark.integration


class TestDispatchAlert:
    def _seed_channel(
        self,
        db_session: Session,
        *,
        name: str = "probe",
        min_severity: str = SEVERITY_INFO,
        enabled: bool = True,
        auth_token: str | None = None,
        tenant_id: uuid.UUID | None = None,
    ) -> AlertChannel:
        row = create_channel(
            db_session,
            name=name,
            url=f"https://hooks.example.com/{name}",
            enabled=enabled,
            min_severity=min_severity,
            auth_token=auth_token,
            tenant_id=tenant_id,
        )
        db_session.commit()
        return row

    def test_fires_to_enabled_matching_channel(self, db_session: Session) -> None:
        self._seed_channel(db_session, name="chan-1")
        poster = FakePoster()
        deliveries = dispatch_alert(
            db_session,
            severity=SEVERITY_CRITICAL,
            title="task failed",
            message="boom",
            fingerprint="probe:deadbeef",
            poster=poster,
            now=NOW,
        )
        db_session.commit()
        assert len(poster.calls) == 1
        assert poster.calls[0]["json_body"]["severity"] == SEVERITY_CRITICAL
        assert poster.calls[0]["json_body"]["fingerprint"] == "probe:deadbeef"
        assert len(deliveries) == 1
        assert deliveries[0].status_code == 200
        assert deliveries[0].sent_at is not None

    def test_skips_disabled_channel(self, db_session: Session) -> None:
        self._seed_channel(db_session, name="disabled", enabled=False)
        poster = FakePoster()
        dispatch_alert(
            db_session,
            severity=SEVERITY_CRITICAL,
            title="t",
            message="m",
            fingerprint="fp",
            poster=poster,
            now=NOW,
        )
        assert poster.calls == []

    def test_skips_below_min_severity_threshold(self, db_session: Session) -> None:
        """A channel with min_severity=warning receives warnings +
        criticals, but NOT info. Test: info-severity dispatch
        targets a warning-min channel -> skipped."""
        self._seed_channel(db_session, name="warn-only", min_severity=SEVERITY_WARNING)
        poster = FakePoster()
        dispatch_alert(
            db_session,
            severity=SEVERITY_INFO,
            title="low",
            message="m",
            fingerprint="fp",
            poster=poster,
            now=NOW,
        )
        assert poster.calls == []

    def test_routes_critical_to_warn_and_critical_channels(self, db_session: Session) -> None:
        """Critical severity goes to every channel with
        min_severity <= critical. A warning-min channel gets it;
        a critical-min channel gets it; an info-min channel gets
        it."""
        self._seed_channel(db_session, name="i", min_severity=SEVERITY_INFO)
        self._seed_channel(db_session, name="w", min_severity=SEVERITY_WARNING)
        self._seed_channel(db_session, name="c", min_severity=SEVERITY_CRITICAL)
        poster = FakePoster()
        dispatch_alert(
            db_session,
            severity=SEVERITY_CRITICAL,
            title="t",
            message="m",
            fingerprint="fp-1",
            poster=poster,
            now=NOW,
        )
        assert len(poster.calls) == 3

    def test_fingerprint_dedups_within_window(self, db_session: Session) -> None:
        """Same fingerprint fires within the window -> second call
        is skipped so oncall isn't paged every 2 minutes."""
        self._seed_channel(db_session, name="dedup")
        poster = FakePoster()
        dispatch_alert(
            db_session,
            severity=SEVERITY_CRITICAL,
            title="first",
            message="m",
            fingerprint="stable-fp",
            poster=poster,
            now=NOW,
        )
        db_session.commit()
        assert len(poster.calls) == 1

        # Second dispatch 5 minutes later - same fingerprint, inside
        # the 1h default window. Should skip.
        dispatch_alert(
            db_session,
            severity=SEVERITY_CRITICAL,
            title="dup",
            message="m",
            fingerprint="stable-fp",
            poster=poster,
            now=NOW + timedelta(minutes=5),
        )
        assert len(poster.calls) == 1  # unchanged

    def test_fingerprint_dedup_after_window_fires_again(self, db_session: Session) -> None:
        self._seed_channel(db_session, name="past-window")
        poster = FakePoster()
        dispatch_alert(
            db_session,
            severity=SEVERITY_CRITICAL,
            title="first",
            message="m",
            fingerprint="fp",
            poster=poster,
            now=NOW,
        )
        db_session.commit()
        # 2 hours later - past the 1h window. Should fire.
        dispatch_alert(
            db_session,
            severity=SEVERITY_CRITICAL,
            title="late",
            message="m",
            fingerprint="fp",
            poster=poster,
            now=NOW + timedelta(hours=2),
        )
        assert len(poster.calls) == 2

    def test_prior_success_then_failure_within_window_still_suppresses(
        self, db_session: Session
    ) -> None:
        """Regression guard for a dedup bug: a single 5xx within
        the window should NOT reset suppression if an earlier 2xx
        already delivered successfully. Otherwise a 30-second
        transient outage during an hour-long incident would page
        oncall every tick until the window rolled over."""
        channel = self._seed_channel(db_session, name="succeed-then-fail")
        ok_poster = FakePoster(status_code=200)
        dispatch_alert(
            db_session,
            severity=SEVERITY_CRITICAL,
            title="first",
            message="m",
            fingerprint="stable-fp-2",
            poster=ok_poster,
            now=NOW,
        )
        db_session.commit()
        # Simulate a 503 retry attempt 30 minutes later WITHOUT going
        # through dispatch_alert (dispatch wouldn't fire because the
        # 200 suppression is already in place). We insert the row
        # directly to exercise the "interleaved failure" scenario
        # that could otherwise happen if a future emission site
        # called dispatch with same fingerprint AND the channel
        # briefly 500'd.
        db_session.add(
            AlertDelivery(
                channel_id=channel.id,
                fingerprint="stable-fp-2",
                severity=SEVERITY_CRITICAL,
                sent_at=None,
                status_code=503,
                error="server error",
            )
        )
        db_session.commit()

        # Tick 45 minutes after the 200 - still within 1h window,
        # and after the 503. Suppression must still hold because
        # the 2xx is still in window.
        later_poster = FakePoster(status_code=200)
        dispatch_alert(
            db_session,
            severity=SEVERITY_CRITICAL,
            title="should-suppress",
            message="m",
            fingerprint="stable-fp-2",
            poster=later_poster,
            now=NOW + timedelta(minutes=45),
        )
        assert later_poster.calls == [], (
            "2xx-then-5xx-then-tick should stay suppressed; "
            "the 5xx must not shadow the earlier success"
        )

    def test_prior_failed_delivery_does_not_suppress_retry(self, db_session: Session) -> None:
        """A 5xx / network-error response leaves the window open so
        the next tick retries. Only 2xx counts as "delivered."
        This is how operators recover from a transient outage on
        their alerting endpoint."""
        self._seed_channel(db_session, name="retry-probe")
        failing_poster = FakePoster(status_code=None, error="network: timeout")
        dispatch_alert(
            db_session,
            severity=SEVERITY_CRITICAL,
            title="t",
            message="m",
            fingerprint="retry-fp",
            poster=failing_poster,
            now=NOW,
        )
        db_session.commit()

        ok_poster = FakePoster(status_code=200)
        dispatch_alert(
            db_session,
            severity=SEVERITY_CRITICAL,
            title="t",
            message="m",
            fingerprint="retry-fp",
            poster=ok_poster,
            now=NOW + timedelta(minutes=5),
        )
        # First attempt failed -> second attempt was allowed through
        # even within the window.
        assert len(ok_poster.calls) == 1

    def test_auth_token_surfaces_in_authorization_header(self, db_session: Session) -> None:
        self._seed_channel(
            db_session,
            name="auth-probe",
            auth_token="sentinel-routing-key",
        )
        poster = FakePoster()
        dispatch_alert(
            db_session,
            severity=SEVERITY_CRITICAL,
            title="t",
            message="m",
            fingerprint="fp-auth",
            poster=poster,
            now=NOW,
        )
        assert poster.calls[0]["headers"].get("Authorization") == "Bearer sentinel-routing-key"

    def test_custom_auth_header_name_overrides_authorization(self, db_session: Session) -> None:
        """PagerDuty uses ``X-Routing-Key`` / Opsgenie uses
        ``Authorization: GenieKey <key>`` - the ``auth_header_name``
        field lets operators pick the right shape without a
        per-provider channel type. Custom header names are sent
        as-is (no Bearer prefix)."""
        create_channel(
            db_session,
            name="pd-probe",
            url="https://hooks.example.com/pd",
            auth_token="integration-key",
            auth_header_name="X-Routing-Key",
        )
        db_session.commit()
        poster = FakePoster()
        dispatch_alert(
            db_session,
            severity=SEVERITY_CRITICAL,
            title="t",
            message="m",
            fingerprint="fp-pd",
            poster=poster,
            now=NOW,
        )
        assert poster.calls[0]["headers"].get("X-Routing-Key") == "integration-key"
        assert "Authorization" not in poster.calls[0]["headers"]

    def test_tenant_scoped_dispatch_only_targets_matching_channels(
        self,
        db_session: Session,
    ) -> None:
        tenant_a = uuid.uuid4()
        tenant_b = uuid.uuid4()
        self._seed_channel(db_session, name="tenant-a", tenant_id=tenant_a)
        self._seed_channel(db_session, name="tenant-b", tenant_id=tenant_b)
        poster = FakePoster()

        deliveries = dispatch_alert(
            db_session,
            severity=SEVERITY_CRITICAL,
            title="quality failed",
            message="boom",
            fingerprint="quality:tenant-scope",
            poster=poster,
            now=NOW,
            tenant_id=tenant_a,
        )

        assert len(poster.calls) == 1
        assert poster.calls[0]["url"].endswith("/tenant-a")
        assert len(deliveries) == 1
        assert deliveries[0].tenant_id == tenant_a
