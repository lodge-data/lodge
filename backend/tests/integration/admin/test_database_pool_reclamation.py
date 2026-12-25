"""Production pool policy frees cold backends without reducing available slots."""

import time

from backend import app_database


def test_pool_reuses_hot_connection_and_recovers_reaped_idle_connection(database_url, monkeypatch):
    monkeypatch.setattr(app_database, "sync_database_url", database_url)
    pool = app_database._engine(pool_size=2, max_overflow=0, pool_timeout=1)
    try:
        first, second = pool.connect(), pool.connect()
        first_pid = first.exec_driver_sql("SELECT pg_backend_pid()").scalar_one()
        second_pid = second.exec_driver_sql("SELECT pg_backend_pid()").scalar_one()
        # Age a busy connection past the former five-minute recycle boundary.
        # Server-side idle expiry must not force active review sessions cold.
        second.connection._connection_record.starttime -= 301
        first.close()
        second.close()
        with pool.connect() as hot:
            assert hot.exec_driver_sql("SELECT pg_backend_pid()").scalar_one() == second_pid
            hot.exec_driver_sql("SET idle_session_timeout = '50ms'")
            hot.commit()
        time.sleep(0.2)
        with pool.connect() as recovered:
            assert recovered.exec_driver_sql("SELECT pg_backend_pid()").scalar_one() not in {
                first_pid,
                second_pid,
            }
            assert recovered.exec_driver_sql("SELECT 1").scalar_one() == 1
        # The policy keeps the same two simultaneous checkout slots available.
        with pool.connect() as a, pool.connect() as b:
            assert (
                a.exec_driver_sql("SELECT pg_backend_pid()").scalar_one()
                != b.exec_driver_sql("SELECT pg_backend_pid()").scalar_one()
            )
    finally:
        pool.dispose()
