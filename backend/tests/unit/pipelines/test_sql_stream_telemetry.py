"""Stream fetch latency belongs to reads, not the consuming application loop."""

from time import perf_counter

import pytest
from sqlalchemy import text

from backend.core.observability import sql_operation_counter as counter


@pytest.fixture(autouse=True)
def reset_counter():
    counter.reset_sql_counter()
    yield
    counter.reset_sql_counter()


def test_fetch_time_excludes_consumers_and_keeps_statement_count(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(counter, "perf_counter", lambda: clock[0])
    counter.activate_sql_counter()
    counter.record_raw_sql_elapsed(0.25)

    def batches():
        clock[0] += 2
        yield [1, 2]
        clock[0] += 3
        yield [3]

    rows = []
    for row in counter.measured_sql_rows(batches()):
        rows.append(row)
        clock[0] += 100
    assert rows == [1, 2, 3]
    assert counter.sql_counter_snapshot() == (1, 5.25)


def test_failed_fetch_is_measured_and_propagates(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(counter, "perf_counter", lambda: clock[0])
    counter.activate_sql_counter()

    def batches():
        yield [1]
        clock[0] += 7
        raise OSError("read failed")

    rows = counter.measured_sql_rows(batches())
    assert next(rows) == 1
    with pytest.raises(OSError, match="read failed"):
        next(rows)
    assert counter.sql_counter_snapshot() == (0, 7)


def test_disabled_counter_preserves_rows_without_clock_sampling(monkeypatch):
    def unexpected_clock():
        raise AssertionError("disabled telemetry sampled a clock")

    monkeypatch.setattr(counter, "perf_counter", unexpected_clock)
    assert list(counter.measured_sql_rows([[1, 2], [3]])) == [1, 2, 3]
    assert counter.sql_counter_snapshot() is None


def test_stream_does_not_fetch_ahead_of_current_partition():
    fetched = []

    def batches():
        for number in range(3):
            fetched.append(number)
            yield [number * 2, number * 2 + 1]

    rows = counter.measured_sql_rows(batches())
    assert next(rows) == 0
    assert next(rows) == 1
    assert fetched == [0]
    rows.close()
    assert fetched == [0]


def test_real_server_cursor_fetch_is_counted_once(engine):
    with engine.connect() as connection:
        counter.activate_sql_counter()
        started = perf_counter()
        result = connection.execute(
            text("SELECT n, pg_sleep(0.005) FROM generate_series(1, 40) AS n")
            .execution_options(yield_per=5)
        )
        opened = counter.sql_counter_snapshot()
        rows = list(counter.measured_sql_rows(result.partitions(5)))
        elapsed = perf_counter() - started
        final = counter.sql_counter_snapshot()
        result.close()
        assert [row[0] for row in rows] == list(range(1, 41))
        assert opened is not None and final is not None
        assert opened[0] == final[0] == 1
        assert final[1] - opened[1] >= 0.15
        assert final[1] <= elapsed
