"""Tests for partition specs + decorator wiring."""

from __future__ import annotations

from datetime import date, datetime, timezone

import pytest

from backend.modules.asset_graph import (
    DailyPartitionSpec,
    HourlyPartitionSpec,
    _clear_registry,
    asset,
    get_asset,
    keys_iter,
)

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _reset():
    _clear_registry()
    yield
    _clear_registry()


class TestHourlyKeyFor:
    def test_truncates_to_hour(self) -> None:
        spec = HourlyPartitionSpec(start=datetime(2026, 1, 1, tzinfo=timezone.utc))
        key = spec.key_for(datetime(2026, 4, 19, 14, 37, 55, tzinfo=timezone.utc))
        assert key == "2026-04-19T14"

    def test_naive_input_treated_as_utc(self) -> None:
        spec = HourlyPartitionSpec(start=datetime(2026, 1, 1))
        # Naive input doesn't crash and normalizes to UTC — same
        # convention as every other timestamp handler.
        key = spec.key_for(datetime(2026, 4, 19, 14, 0))
        assert key == "2026-04-19T14"


class TestHourlyKeysIn:
    def test_inclusive_start_exclusive_end(self) -> None:
        spec = HourlyPartitionSpec(start=datetime(2026, 1, 1, tzinfo=timezone.utc))
        since = datetime(2026, 4, 19, 10, tzinfo=timezone.utc)
        until = datetime(2026, 4, 19, 14, tzinfo=timezone.utc)
        keys = spec.keys_in(since, until)
        assert keys == (
            "2026-04-19T10",
            "2026-04-19T11",
            "2026-04-19T12",
            "2026-04-19T13",
        )

    def test_start_boundary_clamps_to_spec_start(self) -> None:
        # Caller asks for a window before the spec's start date —
        # spec clamps to its own start rather than emitting
        # pre-history keys.
        spec = HourlyPartitionSpec(start=datetime(2026, 4, 19, 12, tzinfo=timezone.utc))
        since = datetime(2026, 4, 19, 8, tzinfo=timezone.utc)
        until = datetime(2026, 4, 19, 14, tzinfo=timezone.utc)
        assert spec.keys_in(since, until) == ("2026-04-19T12", "2026-04-19T13")

    def test_empty_window_returns_empty(self) -> None:
        spec = HourlyPartitionSpec(start=datetime(2026, 1, 1, tzinfo=timezone.utc))
        dt = datetime(2026, 4, 19, 12, tzinfo=timezone.utc)
        assert spec.keys_in(dt, dt) == ()


class TestDailyKeyFor:
    def test_date_only_iso_key(self) -> None:
        spec = DailyPartitionSpec(start=date(2026, 1, 1))
        key = spec.key_for(datetime(2026, 4, 19, 14, 37, tzinfo=timezone.utc))
        assert key == "2026-04-19"


class TestDailyKeysIn:
    def test_midnight_end_excludes_that_day(self) -> None:
        # until at midnight UTC = end of previous day's partition;
        # that day's key isn't emitted (partition hasn't finished).
        spec = DailyPartitionSpec(start=date(2026, 1, 1))
        since = datetime(2026, 4, 17, tzinfo=timezone.utc)
        until = datetime(2026, 4, 20, tzinfo=timezone.utc)
        keys = spec.keys_in(since, until)
        assert keys == ("2026-04-17", "2026-04-18", "2026-04-19")

    def test_midday_end_includes_today(self) -> None:
        # until mid-day = today's partition is partially-elapsed,
        # still emittable so backfill can redo today if asked.
        spec = DailyPartitionSpec(start=date(2026, 1, 1))
        since = datetime(2026, 4, 19, tzinfo=timezone.utc)
        until = datetime(2026, 4, 19, 14, tzinfo=timezone.utc)
        assert spec.keys_in(since, until) == ("2026-04-19",)

    def test_start_boundary_clamps(self) -> None:
        spec = DailyPartitionSpec(start=date(2026, 4, 15))
        since = datetime(2026, 4, 10, tzinfo=timezone.utc)
        until = datetime(2026, 4, 17, tzinfo=timezone.utc)
        # 4/15, 4/16 only — pre-start days never emitted.
        assert spec.keys_in(since, until) == ("2026-04-15", "2026-04-16")


class TestKeysIter:
    def test_streaming_matches_tuple(self) -> None:
        spec = DailyPartitionSpec(start=date(2026, 1, 1))
        since = datetime(2026, 4, 17, tzinfo=timezone.utc)
        until = datetime(2026, 4, 20, tzinfo=timezone.utc)
        assert tuple(keys_iter(spec, since, until)) == spec.keys_in(since, until)


class TestDecoratorWiring:
    def test_partitions_attached_to_definition(self) -> None:
        spec = DailyPartitionSpec(start=date(2026, 1, 1))

        @asset(key="daily_sales", partitions=spec)
        def _daily(*, context):
            return None

        defn = get_asset("daily_sales")
        assert defn.partitions is spec

    def test_unpartitioned_asset_has_none(self) -> None:
        @asset(key="singleton")
        def _s(*, context):
            return None

        assert get_asset("singleton").partitions is None


class TestRunContextPartitionKey:
    def test_default_partition_key_is_none(self) -> None:
        from backend.modules.asset_graph import RunContext

        ctx = RunContext(
            session=object(),  # type: ignore[arg-type]
            upstream={},
            now=datetime.now(timezone.utc),
        )
        assert ctx.partition_key is None

    def test_partition_key_carried_through(self) -> None:
        from backend.modules.asset_graph import RunContext

        ctx = RunContext(
            session=object(),  # type: ignore[arg-type]
            upstream={},
            now=datetime.now(timezone.utc),
            partition_key="2026-04-19T14",
        )
        assert ctx.partition_key == "2026-04-19T14"


class TestStartAlignment:
    def test_hourly_rejects_non_hour_aligned_start(self) -> None:
        # Silent truncation would decouple frozen-dataclass
        # equality from effective behavior — a spec used as a
        # cache key would silently match a different spec.
        with pytest.raises(ValueError, match="hour-aligned"):
            HourlyPartitionSpec(start=datetime(2026, 1, 1, 0, 30, tzinfo=timezone.utc))

    def test_hourly_accepts_hour_aligned_start(self) -> None:
        HourlyPartitionSpec(start=datetime(2026, 1, 1, 14, tzinfo=timezone.utc))


class TestSpecImmutability:
    def test_daily_spec_is_frozen(self) -> None:
        spec = DailyPartitionSpec(start=date(2026, 1, 1))
        with pytest.raises(Exception):  # FrozenInstanceError subclass
            spec.start = date(2027, 1, 1)  # type: ignore[misc]

    def test_hourly_spec_is_frozen(self) -> None:
        spec = HourlyPartitionSpec(start=datetime(2026, 1, 1, tzinfo=timezone.utc))
        with pytest.raises(Exception):
            spec.start = datetime(2027, 1, 1, tzinfo=timezone.utc)  # type: ignore[misc]


class TestSpecEquality:
    def test_two_specs_with_same_start_compare_equal(self) -> None:
        # Frozen dataclass gives structural equality — useful for
        # test-helper reuse + cache keys.
        a = DailyPartitionSpec(start=date(2026, 1, 1))
        b = DailyPartitionSpec(start=date(2026, 1, 1))
        assert a == b
        assert hash(a) == hash(b)


class TestTZHandling:
    def test_window_crossing_midnight_handled_correctly(self) -> None:
        spec = HourlyPartitionSpec(start=datetime(2026, 1, 1, tzinfo=timezone.utc))
        since = datetime(2026, 4, 19, 22, tzinfo=timezone.utc)
        until = datetime(2026, 4, 20, 2, tzinfo=timezone.utc)
        assert spec.keys_in(since, until) == (
            "2026-04-19T22",
            "2026-04-19T23",
            "2026-04-20T00",
            "2026-04-20T01",
        )
