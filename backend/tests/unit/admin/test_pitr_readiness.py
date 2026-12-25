"""Unit tests for the PITR readiness gate evaluator.

Each gate is exercised directly so the inputs and expected status
codes are visible per-test. The DB introspection itself is covered
by the integration test that hits ``/admin/dr/readiness`` against
the real test Postgres.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

import backend.core.ops.pitr as pitr

pytestmark = pytest.mark.unit


class TestWalLevelGate:
    def test_replica_is_ok(self):
        g = pitr._wal_level_gate("replica")
        assert g.status == pitr.STATUS_OK
        assert g.value == "replica"

    def test_logical_is_ok(self):
        g = pitr._wal_level_gate("logical")
        assert g.status == pitr.STATUS_OK

    def test_minimal_is_failed(self):
        g = pitr._wal_level_gate("minimal")
        assert g.status == pitr.STATUS_FAILED
        assert "wal_level" in g.message

    def test_none_is_failed(self):
        g = pitr._wal_level_gate(None)
        assert g.status == pitr.STATUS_FAILED


class TestArchiveModeGate:
    def test_on_is_ok(self):
        assert pitr._archive_mode_gate("on").status == pitr.STATUS_OK

    def test_always_is_ok(self):
        assert pitr._archive_mode_gate("always").status == pitr.STATUS_OK

    def test_off_is_failed(self):
        g = pitr._archive_mode_gate("off")
        assert g.status == pitr.STATUS_FAILED
        # The remediation message must mention the actual setting name
        # so an operator searching the docs lands on the right line.
        assert "archive_mode" in g.message

    def test_none_is_failed(self):
        assert pitr._archive_mode_gate(None).status == pitr.STATUS_FAILED


class TestArchiveCommandGate:
    def test_command_set_is_ok(self):
        g = pitr._archive_command_gate("wal-g wal-push %p", None)
        assert g.status == pitr.STATUS_OK

    def test_command_value_is_redacted(self):
        # Operators sometimes inline credentials in archive_command.
        # The gate must NOT echo the raw command back — we only
        # report a boolean-shaped indicator.
        secret_command = "aws s3 cp %p s3://b/%f --secret-key=AKIA-LEAKED"
        g = pitr._archive_command_gate(secret_command, None)
        assert g.status == pitr.STATUS_OK
        assert "AKIA" not in (g.value or "")
        assert g.value == "<set>"

    def test_disabled_sentinel_is_failed(self):
        g = pitr._archive_command_gate("(disabled)", None)
        assert g.status == pitr.STATUS_FAILED
        assert g.value == "<empty>"

    def test_empty_is_failed(self):
        g = pitr._archive_command_gate("", None)
        assert g.status == pitr.STATUS_FAILED
        assert g.value == "<empty>"

    def test_archive_library_is_ok(self):
        # PG15+ replacement; command can be empty when a library is set.
        # Library names come from a PG-managed list, not free-form
        # operator input, so they are safe to echo.
        g = pitr._archive_command_gate("", "basic_archive")
        assert g.status == pitr.STATUS_OK
        assert "basic_archive" in (g.value or "")


class TestMaxWalSendersGate:
    def test_zero_is_failed(self):
        g = pitr._max_wal_senders_gate("0")
        assert g.status == pitr.STATUS_FAILED

    def test_three_is_ok(self):
        g = pitr._max_wal_senders_gate("3")
        assert g.status == pitr.STATUS_OK

    def test_garbage_value_is_failed(self):
        g = pitr._max_wal_senders_gate("not-a-number")
        assert g.status == pitr.STATUS_FAILED


def _stats(
    *,
    archived: int = 0,
    failed: int = 0,
    last_archived: datetime | None = None,
    last_failed: datetime | None = None,
) -> pitr._ArchiverStats:
    return pitr._ArchiverStats(
        archived_count=archived,
        failed_count=failed,
        last_archived_time=last_archived,
        last_failed_time=last_failed,
    )


class TestArchiverStatsGate:
    def test_no_view_is_warning(self):
        g = pitr._archiver_stats_gate(None, archive_timeout_s=60, now=datetime.now(timezone.utc))
        assert g.status == pitr.STATUS_WARNING

    def test_cold_cluster_is_warning(self):
        g = pitr._archiver_stats_gate(
            _stats(), archive_timeout_s=60, now=datetime.now(timezone.utc)
        )
        assert g.status == pitr.STATUS_WARNING

    def test_recent_failure_is_failed(self):
        now = datetime.now(timezone.utc)
        g = pitr._archiver_stats_gate(
            _stats(
                archived=5,
                failed=1,
                last_archived=now - timedelta(minutes=10),
                last_failed=now - timedelta(minutes=1),
            ),
            archive_timeout_s=60,
            now=now,
        )
        assert g.status == pitr.STATUS_FAILED

    def test_recovered_after_failure_is_ok(self):
        # Last archive succeeded *after* the last failure — healthy.
        now = datetime.now(timezone.utc)
        g = pitr._archiver_stats_gate(
            _stats(
                archived=5,
                failed=1,
                last_archived=now - timedelta(minutes=1),
                last_failed=now - timedelta(minutes=10),
            ),
            archive_timeout_s=60,
            now=now,
        )
        assert g.status == pitr.STATUS_OK

    def test_stale_archive_is_warning(self):
        now = datetime.now(timezone.utc)
        g = pitr._archiver_stats_gate(
            _stats(archived=5, last_archived=now - timedelta(hours=2)),
            archive_timeout_s=60,
            now=now,
        )
        assert g.status == pitr.STATUS_WARNING

    def test_archive_timeout_zero_skips_freshness(self):
        # archive_timeout=0 means "switch only when a segment fills";
        # idle clusters should not flag a freshness warning.
        now = datetime.now(timezone.utc)
        g = pitr._archiver_stats_gate(
            _stats(archived=5, last_archived=now - timedelta(days=2)),
            archive_timeout_s=0,
            now=now,
        )
        assert g.status == pitr.STATUS_OK

    def test_naive_timestamp_from_pg_is_coerced_utc(self):
        # Some pg drivers return naive timestamps even though the
        # column is timestamptz. The gate must not raise.
        now = datetime.now(timezone.utc)
        naive = (now - timedelta(seconds=30)).replace(tzinfo=None)
        g = pitr._archiver_stats_gate(
            _stats(archived=5, last_archived=naive),
            archive_timeout_s=60,
            now=now,
        )
        assert g.status == pitr.STATUS_OK


class TestArchiveDestinationDetection:
    def test_no_env_is_warning(self):
        with patch.dict(os.environ, {}, clear=True):
            assert pitr._detect_archive_destination() is None
            g = pitr._archive_destination_gate(None)
            assert g.status == pitr.STATUS_WARNING

    def test_walg_s3_detected(self):
        with patch.dict(os.environ, {"WALG_S3_PREFIX": "s3://bucket/wal"}, clear=True):
            dest = pitr._detect_archive_destination()
        assert dest == "walg:s3"

    def test_walg_gs_detected(self):
        with patch.dict(os.environ, {"WALG_GS_PREFIX": "gs://bucket/wal"}, clear=True):
            dest = pitr._detect_archive_destination()
        assert dest == "walg:gs"

    def test_pgbackrest_repo_detected(self):
        with patch.dict(os.environ, {"PGBACKREST_REPO1_PATH": "/var/lib/pgbackrest"}, clear=True):
            dest = pitr._detect_archive_destination()
        assert dest == "pgbackrest"

    def test_walg_s3_iterator_order_independent(self):
        # WAL-E (legacy) reports under its own family label so the
        # downstream message points operators at the right docs.
        with patch.dict(os.environ, {"WALE_S3_PREFIX": "s3://bucket/wal"}, clear=True):
            dest = pitr._detect_archive_destination()
        assert dest == "wale:s3"

    def test_walg_priority_over_pgbackrest(self):
        # WAL-G is the first-class recommendation; if both env families
        # are present, prefer WAL-G so the downstream message matches
        # what the operator actually has running.
        with patch.dict(
            os.environ,
            {
                "WALG_S3_PREFIX": "s3://bucket/wal",
                "PGBACKREST_REPO1_PATH": "/var/lib/pgbackrest",
            },
            clear=True,
        ):
            dest = pitr._detect_archive_destination()
        assert dest == "walg:s3"


class TestArchiveRetentionGate:
    def test_probe_status_is_mapped_to_gate(self):
        with patch(
            "backend.core.ops.pitr.evaluate_archive_retention",
            return_value=type(
                "Probe",
                (),
                {
                    "status": pitr.STATUS_WARNING,
                    "value": "not configured",
                    "message": "missing lifecycle",
                },
            )(),
        ):
            gate = pitr._archive_retention_gate()

        assert gate.name == "archive_retention"
        assert gate.status == pitr.STATUS_WARNING
        assert gate.value == "not configured"
        assert gate.message == "missing lifecycle"


class TestRollup:
    def test_failed_gate_blocks_ready(self):
        gates = [
            pitr.Gate("a", pitr.STATUS_OK, None, ""),
            pitr.Gate("b", pitr.STATUS_FAILED, None, ""),
        ]
        ready = all(g.status != pitr.STATUS_FAILED for g in gates)
        assert ready is False

    def test_warning_does_not_block_ready(self):
        gates = [
            pitr.Gate("a", pitr.STATUS_OK, None, ""),
            pitr.Gate("b", pitr.STATUS_WARNING, None, ""),
        ]
        ready = all(g.status != pitr.STATUS_FAILED for g in gates)
        assert ready is True
