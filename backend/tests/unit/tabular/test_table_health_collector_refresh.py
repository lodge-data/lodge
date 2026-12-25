"""Metrics reads cannot consume the API pool during lock contention."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from backend.core.observability.table_health_collector import TableHealthCollector

pytestmark = pytest.mark.unit


def test_failed_refresh_preserves_cache_and_cools_down(monkeypatch):
    import backend.app_database as app_database

    engine = MagicMock()
    connection = engine.begin.return_value.__enter__.return_value
    connection.execute.side_effect = RuntimeError("lock timeout")
    monkeypatch.setattr(app_database, "engine", engine)
    collector = TableHealthCollector()
    collector._snapshots = [SimpleNamespace(holder="session", age=7)]
    first = list(collector.collect())
    second = list(collector.collect())
    assert engine.begin.call_count == 1
    assert first[-1].samples[0].value == second[-1].samples[0].value == 7


def test_overlapping_scrape_uses_cache_without_another_connection(monkeypatch):
    import backend.app_database as app_database

    engine = MagicMock()
    monkeypatch.setattr(app_database, "engine", engine)
    collector = TableHealthCollector()
    collector._refresh_lock.acquire()
    try:
        assert len(list(collector.collect())) == 4
        engine.begin.assert_not_called()
    finally:
        collector._refresh_lock.release()


def test_successful_refresh_bounds_queries_and_reuses_cache(monkeypatch):
    import backend.app_database as app_database

    engine = MagicMock()
    connection = engine.begin.return_value.__enter__.return_value
    connection.execute.side_effect = [[], [], [], [SimpleNamespace(holder="session", age=3)]]
    monkeypatch.setattr(app_database, "engine", engine)
    collector = TableHealthCollector()
    list(collector.collect())
    list(collector.collect())
    assert engine.begin.call_count == 1
    assert [str(call.args[0]) for call in connection.execute.call_args_list[:2]] == [
        "SET LOCAL lock_timeout = '250ms'",
        "SET LOCAL statement_timeout = '2s'",
    ]
