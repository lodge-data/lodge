"""Tests for the retention purge helpers.

Covers the cutoff computation. Full hard-delete behavior against a real
database is exercised by the integration test layer (not written here
because the in-process model imports require a running Postgres
container, which the unit test tier deliberately avoids).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from backend.core.ops.retention import PurgeResult, _cutoff

pytestmark = pytest.mark.unit


class TestCutoff:
    def test_subtracts_retention_days(self):
        now = datetime(2026, 4, 7, 12, 0, 0, tzinfo=timezone.utc)
        result = _cutoff(now, retention_days=30)
        assert result == now - timedelta(days=30)

    def test_zero_retention_returns_now(self):
        now = datetime(2026, 4, 7, tzinfo=timezone.utc)
        assert _cutoff(now, retention_days=0) == now

    def test_negative_retention_returns_future_cutoff(self):
        """Negative values would effectively purge everything including
        future-dated soft deletes. Not a use case we support but the
        function shouldn't crash."""
        now = datetime(2026, 4, 7, tzinfo=timezone.utc)
        result = _cutoff(now, retention_days=-1)
        assert result > now

    def test_timezone_preserved(self):
        now = datetime(2026, 4, 7, 12, 0, 0, tzinfo=timezone.utc)
        assert _cutoff(now, retention_days=30).tzinfo == timezone.utc


class TestPurgeResultDataclass:
    def test_frozen(self):
        result = PurgeResult(
            cutoff=datetime.now(timezone.utc),
            documents_purged=5,
            chunks_purged=42,
        )
        with pytest.raises((AttributeError, TypeError)):
            result.documents_purged = 10  # type: ignore[misc]

    def test_fields(self):
        cutoff = datetime(2026, 3, 8, tzinfo=timezone.utc)
        result = PurgeResult(cutoff=cutoff, documents_purged=3, chunks_purged=15)
        assert result.cutoff == cutoff
        assert result.documents_purged == 3
        assert result.chunks_purged == 15
