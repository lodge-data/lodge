"""Prometheus view of table bloat and of snapshots that stop vacuum.

A table whose heap holds far more bytes than its live rows can fill, or whose
dead versions outnumber its live ones, makes every scan and every row lookup
pay for versions nobody can see. A hot counter table of a few rows can grow
to many megabytes that way and make its row lookups expensive.
Vacuum can only remove versions older than the oldest open snapshot, so the
snapshot age is exported beside the tables it holds back.

Only tables that already look unhealthy are exported, so the series count stays
small on a database with hundreds of tables.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Iterator
from threading import Lock

from prometheus_client.core import GaugeMetricFamily
from prometheus_client.registry import Collector
from sqlalchemy import text

logger = logging.getLogger(__name__)

# A heap row cannot exceed a page; large values live in TOAST. More than 8KB of
# heap per live row therefore means dead space, whatever the table stores.
_TABLES = text(
    """
    WITH persistent_tables AS MATERIALIZED (
        SELECT stats.*
        FROM pg_stat_user_tables stats
        JOIN pg_class relation ON relation.oid = stats.relid
        WHERE relation.relpersistence != 't'
    )
    SELECT relname AS "table",
           n_live_tup AS live,
           n_dead_tup AS dead,
           size.heap_bytes,
           extract(epoch FROM now() - greatest(last_vacuum, last_autovacuum)) AS since_vacuum
    FROM persistent_tables
    CROSS JOIN LATERAL (SELECT pg_relation_size(relid) AS heap_bytes) size
    WHERE (size.heap_bytes > 16 * 1024 * 1024
           AND size.heap_bytes / greatest(n_live_tup, 1) > 8192)
       OR n_dead_tup > 50000
    ORDER BY n_dead_tup DESC
    LIMIT 25
    """
)
# Every API replica is scraped; the answer is the same database-wide, so each
# replica queries at most once per interval and serves the cached rows between.
_CACHE_SECONDS = 60.0
_SNAPSHOTS = text(
    """
    SELECT 'session' AS holder, max(age(backend_xmin)) AS age FROM pg_stat_activity
    UNION ALL SELECT 'replication_slot', max(greatest(age(xmin), age(catalog_xmin)))
              FROM pg_replication_slots
    UNION ALL SELECT 'prepared_transaction', max(age(transaction)) FROM pg_prepared_xacts
    """
)


class TableHealthCollector(Collector):
    """Export bloated tables and the age of the oldest vacuum-blocking snapshot."""

    def __init__(self) -> None:
        self._read_at = float("-inf")
        self._tables: list = []
        self._snapshots: list = []
        self._refresh_lock = Lock()

    def _refresh(self) -> None:
        if time.monotonic() - self._read_at < _CACHE_SECONDS:
            return
        if not self._refresh_lock.acquire(blocking=False):
            return
        try:
            if time.monotonic() - self._read_at < _CACHE_SECONDS:
                return
            from backend.app_database import engine

            try:
                with engine.begin() as connection:
                    connection.execute(text("SET LOCAL lock_timeout = '250ms'"))
                    connection.execute(text("SET LOCAL statement_timeout = '2s'"))
                    tables = list(connection.execute(_TABLES))
                    snapshots = list(connection.execute(_SNAPSHOTS))
                self._tables, self._snapshots = tables, snapshots
            finally:
                # Failed reads also cool down; scrapes must not exhaust the API pool.
                self._read_at = time.monotonic()
        finally:
            self._refresh_lock.release()

    def collect(self) -> Iterator[GaugeMetricFamily]:
        heap = GaugeMetricFamily(
            "lodge_db_table_heap_bytes",
            "Heap size of a table that is bloated or carries many dead rows.",
            labels=["table"],
        )
        rows = GaugeMetricFamily(
            "lodge_db_table_rows",
            "Live and dead row versions of the same tables.",
            labels=["table", "state"],
        )
        vacuumed = GaugeMetricFamily(
            "lodge_db_table_seconds_since_vacuum",
            "Seconds since the table was last vacuumed (manually or by autovacuum).",
            labels=["table"],
        )
        snapshot = GaugeMetricFamily(
            "lodge_db_oldest_snapshot_xid_age",
            "Transactions since the oldest snapshot vacuum must preserve, by holder.",
            labels=["holder"],
        )
        try:
            self._refresh()
        except Exception:  # noqa: BLE001 - a scrape must never fail on a stats query
            logger.warning("table health collection failed", exc_info=True)
        for row in self._tables:
            heap.add_metric([row.table], float(row.heap_bytes))
            rows.add_metric([row.table, "live"], float(row.live))
            rows.add_metric([row.table, "dead"], float(row.dead))
            if row.since_vacuum is not None:
                vacuumed.add_metric([row.table], float(row.since_vacuum))
        for row in self._snapshots:
            if row.age is not None:
                snapshot.add_metric([row.holder], float(row.age))
        yield heap
        yield rows
        yield vacuumed
        yield snapshot


_registered = False


def register_table_health_collector() -> None:
    """Register once per process; metrics setup can run more than once."""
    global _registered
    if _registered:
        return
    from backend.core.observability.metrics_export import DATABASE_REGISTRY

    DATABASE_REGISTRY.register(TableHealthCollector())
    _registered = True


__all__ = ["TableHealthCollector", "register_table_health_collector"]
