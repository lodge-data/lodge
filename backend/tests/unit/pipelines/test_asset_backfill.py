"""Tests for backfill_asset."""

from __future__ import annotations

from datetime import date, datetime, timezone

import pytest
from sqlmodel import Session

from backend.modules.asset_graph import (
    DailyPartitionSpec,
    RunContext,
    RunStatus,
    _clear_registry,
    asset,
    backfill_asset,
    build_graph,
)

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _reset():
    _clear_registry()
    yield
    _clear_registry()


class TestBackfillBasics:
    def test_iterates_all_partitions_in_window(self, db_session: Session) -> None:
        seen: list[str] = []

        @asset(
            key="daily",
            partitions=DailyPartitionSpec(start=date(2026, 1, 1)),
        )
        def _daily(*, context: RunContext):
            assert context.partition_key is not None
            seen.append(context.partition_key)
            return None

        graph = build_graph()
        result = backfill_asset(
            db_session,
            graph,
            "daily",
            since=datetime(2026, 4, 17, tzinfo=timezone.utc),
            until=datetime(2026, 4, 20, tzinfo=timezone.utc),
        )
        assert result.total == 3
        assert result.succeeded == 3
        assert seen == ["2026-04-17", "2026-04-18", "2026-04-19"]

    def test_unpartitioned_asset_rejected(self, db_session: Session) -> None:
        @asset(key="singleton")
        def _s(*, context: RunContext):
            return None

        graph = build_graph()
        with pytest.raises(ValueError, match="not partitioned"):
            backfill_asset(
                db_session,
                graph,
                "singleton",
                since=datetime(2026, 4, 17, tzinfo=timezone.utc),
                until=datetime(2026, 4, 20, tzinfo=timezone.utc),
            )

    def test_unknown_key_rejected(self, db_session: Session) -> None:
        graph = build_graph()
        with pytest.raises(ValueError, match="not in graph"):
            backfill_asset(
                db_session,
                graph,
                "does_not_exist",
                since=datetime(2026, 4, 17, tzinfo=timezone.utc),
                until=datetime(2026, 4, 20, tzinfo=timezone.utc),
            )


class TestFailureIsolation:
    def test_one_partition_failure_does_not_abort_window(self, db_session: Session) -> None:
        @asset(
            key="flaky",
            partitions=DailyPartitionSpec(start=date(2026, 1, 1)),
        )
        def _flaky(*, context: RunContext):
            if context.partition_key == "2026-04-18":
                raise RuntimeError("second partition bad")
            return None

        graph = build_graph()
        result = backfill_asset(
            db_session,
            graph,
            "flaky",
            since=datetime(2026, 4, 17, tzinfo=timezone.utc),
            until=datetime(2026, 4, 20, tzinfo=timezone.utc),
        )
        assert result.total == 3
        assert result.succeeded == 2
        assert result.failed == 1
        bad = next(r for r in result.per_partition if r.status == RunStatus.FAILED)
        assert bad.partition_key == "2026-04-18"
        assert "second partition bad" in (bad.error or "")


class TestCascade:
    def test_cascade_extends_to_downstream_partitioned(self, db_session: Session) -> None:
        calls: list[tuple[str, str]] = []  # (asset_key, partition_key)
        spec = DailyPartitionSpec(start=date(2026, 1, 1))

        @asset(key="raw", partitions=spec)
        def _raw(*, context: RunContext):
            calls.append(("raw", context.partition_key or ""))
            return None

        @asset(key="cleaned", deps=["raw"], partitions=spec)
        def _cleaned(*, context: RunContext):
            calls.append(("cleaned", context.partition_key or ""))
            return None

        graph = build_graph()
        result = backfill_asset(
            db_session,
            graph,
            "raw",
            since=datetime(2026, 4, 18, tzinfo=timezone.utc),
            until=datetime(2026, 4, 20, tzinfo=timezone.utc),
            cascade=True,
        )
        # 2 partitions × 2 assets = 4 invocations.
        assert result.total == 4
        # raw must complete ALL partitions before cleaned runs
        # ANY — topological invariant inside the cascade.
        first_cleaned = next(i for i, call in enumerate(calls) if call[0] == "cleaned")
        assert all(call[0] == "raw" for call in calls[:first_cleaned])

    def test_cascade_skips_unpartitioned_downstream(self, db_session: Session) -> None:
        # downstream without a PartitionSpec shouldn't be
        # re-materialized by a partitioned backfill — the
        # abstraction mismatch means there's no "partition" to
        # run it for.
        spec = DailyPartitionSpec(start=date(2026, 1, 1))

        @asset(key="raw", partitions=spec)
        def _raw(*, context: RunContext):
            return None

        @asset(key="metric", deps=["raw"])  # unpartitioned
        def _metric(*, context: RunContext):
            raise AssertionError("unpartitioned downstream must NOT run")

        graph = build_graph()
        result = backfill_asset(
            db_session,
            graph,
            "raw",
            since=datetime(2026, 4, 18, tzinfo=timezone.utc),
            until=datetime(2026, 4, 20, tzinfo=timezone.utc),
            cascade=True,
        )
        # Only raw's 2 partitions — metric never ran.
        assert all(r.key == "raw" for r in result.per_partition)

    def test_no_cascade_leaves_downstream_alone(self, db_session: Session) -> None:
        spec = DailyPartitionSpec(start=date(2026, 1, 1))

        @asset(key="raw", partitions=spec)
        def _raw(*, context: RunContext):
            return None

        @asset(key="cleaned", deps=["raw"], partitions=spec)
        def _cleaned(*, context: RunContext):
            raise AssertionError("downstream must not run without cascade=True")

        graph = build_graph()
        result = backfill_asset(
            db_session,
            graph,
            "raw",
            since=datetime(2026, 4, 18, tzinfo=timezone.utc),
            until=datetime(2026, 4, 20, tzinfo=timezone.utc),
            cascade=False,
        )
        assert all(r.key == "raw" for r in result.per_partition)


class TestCascadePruneAtUnpartitionedBoundary:
    def test_partitioned_grandchild_through_unpartitioned_middle_skipped(
        self, db_session: Session
    ) -> None:
        # Shape: raw(P) → summary(unpart) → report(P). A cascade
        # backfill of raw must NOT include report, because its
        # direct parent (summary) won't re-run in backfill and
        # running report would read a stale summary.
        spec = DailyPartitionSpec(start=date(2026, 1, 1))

        @asset(key="raw", partitions=spec)
        def _raw(*, context: RunContext):
            return None

        @asset(key="summary", deps=["raw"])  # unpartitioned
        def _summary(*, context: RunContext):
            raise AssertionError("unpartitioned middle must not run")

        @asset(key="report", deps=["summary"], partitions=spec)
        def _report(*, context: RunContext):
            raise AssertionError(
                "report must not run — its upstream (summary) didn't re-materialize"
            )

        graph = build_graph()
        result = backfill_asset(
            db_session,
            graph,
            "raw",
            since=datetime(2026, 4, 18, tzinfo=timezone.utc),
            until=datetime(2026, 4, 20, tzinfo=timezone.utc),
            cascade=True,
        )
        # Only raw's partitions — summary (wrong abstraction) and
        # report (upstream broken) are both pruned.
        assert all(r.key == "raw" for r in result.per_partition)

    def test_cascade_continues_when_all_ancestors_partitioned(self, db_session: Session) -> None:
        # Control: raw → a → b, all partitioned — cascade reaches b.
        spec = DailyPartitionSpec(start=date(2026, 1, 1))
        seen: list[str] = []

        @asset(key="raw", partitions=spec)
        def _raw(*, context: RunContext):
            seen.append("raw")
            return None

        @asset(key="a", deps=["raw"], partitions=spec)
        def _a(*, context: RunContext):
            seen.append("a")
            return None

        @asset(key="b", deps=["a"], partitions=spec)
        def _b(*, context: RunContext):
            seen.append("b")
            return None

        graph = build_graph()
        result = backfill_asset(
            db_session,
            graph,
            "raw",
            since=datetime(2026, 4, 19, tzinfo=timezone.utc),
            until=datetime(2026, 4, 20, tzinfo=timezone.utc),
            cascade=True,
        )
        # Three assets × one partition = 3 invocations.
        assert result.total == 3
        assert set(seen) == {"raw", "a", "b"}


class TestUpstreamNotInjected:
    def test_compute_gets_empty_upstream_dict(self, db_session: Session) -> None:
        # Backfill MUST NOT pipe in-memory upstream values across
        # partitions — compute should re-read from the DB via
        # context.session + context.partition_key. Piping stale
        # state would be worse than no state.
        seen_upstream: list[dict] = []
        spec = DailyPartitionSpec(start=date(2026, 1, 1))

        @asset(key="raw", partitions=spec)
        def _raw(*, context: RunContext):
            return {"never_seen_by_downstream": True}

        @asset(key="cleaned", deps=["raw"], partitions=spec)
        def _cleaned(*, context: RunContext):
            seen_upstream.append(dict(context.upstream))
            return None

        graph = build_graph()
        backfill_asset(
            db_session,
            graph,
            "raw",
            since=datetime(2026, 4, 19, tzinfo=timezone.utc),
            until=datetime(2026, 4, 20, tzinfo=timezone.utc),
            cascade=True,
        )
        # cleaned's upstream dict was empty — the backfill
        # intentionally does not pipe raw's in-memory value.
        assert seen_upstream == [{}]


class TestTimestampDefault:
    def test_now_defaults_to_current_utc(self, db_session: Session) -> None:
        captured: list[datetime] = []
        spec = DailyPartitionSpec(start=date(2026, 1, 1))

        @asset(key="probe", partitions=spec)
        def _p(*, context: RunContext):
            captured.append(context.now)
            return None

        graph = build_graph()
        before = datetime.now(timezone.utc)
        backfill_asset(
            db_session,
            graph,
            "probe",
            since=datetime(2026, 4, 19, tzinfo=timezone.utc),
            until=datetime(2026, 4, 20, tzinfo=timezone.utc),
        )
        after = datetime.now(timezone.utc)
        assert before <= captured[0] <= after
