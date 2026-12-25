"""The table-health collector reads real catalog statistics without failing a scrape."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from sqlalchemy import text

from backend.tests.support.owner_privileges import schema_owner

pytestmark = pytest.mark.integration


def test_table_health_collector_reports_snapshot_age(engine, monkeypatch):
    import backend.app_database as app_database
    from backend.core.observability.table_health_collector import TableHealthCollector

    monkeypatch.setattr(app_database, "engine", engine)
    families = {family.name: family for family in TableHealthCollector().collect()}
    assert set(families) == {
        "lodge_db_table_heap_bytes",
        "lodge_db_table_rows",
        "lodge_db_table_seconds_since_vacuum",
        "lodge_db_oldest_snapshot_xid_age",
    }
    holders = {
        sample.labels["holder"] for sample in families["lodge_db_oldest_snapshot_xid_age"].samples
    }
    assert "session" in holders


def test_table_health_scan_does_not_wait_for_another_sessions_temp_table(engine):
    from backend.core.observability.table_health_collector import _TABLES

    with engine.connect() as owner:
        owner.execute(text("CREATE TEMP TABLE collector_locked_temp (id integer)"))
        owner.commit()
        try:
            owner.execute(text("ALTER TABLE collector_locked_temp ADD COLUMN value text"))
            with engine.begin() as reader:
                reader.execute(text("SET LOCAL statement_timeout = '1s'"))
                rows = list(reader.execute(_TABLES))
            assert all(row.table != "collector_locked_temp" for row in rows)
        finally:
            owner.rollback()
            owner.execute(text("DROP TABLE collector_locked_temp"))
            owner.commit()


def test_locked_persistent_table_keeps_cached_metrics_and_cools_down(engine, monkeypatch, caplog):
    import backend.app_database as app_database
    from backend.core.observability.table_health_collector import TableHealthCollector

    monkeypatch.setattr(app_database, "engine", engine)
    collector = TableHealthCollector()
    collector._snapshots = [SimpleNamespace(holder="session", age=7)]
    with engine.connect() as owner:
        with schema_owner(owner):
            owner.execute(text("CREATE TABLE collector_locked_persistent (id integer)"))
        owner.commit()
        try:
            with schema_owner(owner):
                owner.execute(text("ALTER TABLE collector_locked_persistent ADD COLUMN value text"))
            first = list(collector.collect())
            second = list(collector.collect())
            assert first[-1].samples[0].value == second[-1].samples[0].value == 7
            assert caplog.text.count("table health collection failed") == 1
            assert "lock timeout" in caplog.text
        finally:
            owner.rollback()
            with schema_owner(owner):
                owner.execute(text("DROP TABLE collector_locked_persistent"))
            owner.commit()
