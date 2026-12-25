"""Security DDL on populated tables must not leave RLS planner estimates blind."""

import uuid
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from backend.tests.support.test_database import RUNTIME_ROLE

SQL = (
    Path(__file__).resolve().parents[3] / "migrations/sql/0690a_refresh_access_statistics.sql"
).read_text()


def _scan(session, table):
    plan = session.exec_driver_sql(
        f"EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) SELECT id FROM {table}"
    ).scalar_one()[0]["Plan"]
    assert plan["Node Type"] == "Seq Scan"
    return plan["Plan Rows"], plan["Actual Rows"]


def test_access_statistics_repair_estimates_without_changing_visible_rows(
    engine, owner_engine, record_property
):
    table = f"access_stats_{uuid.uuid4().hex}"
    with owner_engine.begin() as owner:
        owner.exec_driver_sql(f"CREATE TABLE {table} (id integer PRIMARY KEY)")
        owner.exec_driver_sql(f"INSERT INTO {table} SELECT generate_series(1, 20000)")
        owner.exec_driver_sql(f"ANALYZE {table}")
        owner.exec_driver_sql(
            f"ALTER TABLE {table} ADD access_tuple_id uuid, ADD own_access_tuple_id uuid"
        )
        owner.execute(
            text(f"UPDATE {table} SET access_tuple_id=:hidden WHERE id > 19800"),
            {"hidden": uuid.uuid4()},
        )
        owner.exec_driver_sql(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        owner.exec_driver_sql(
            f"CREATE POLICY lodge_record_access ON {table} USING (access_tuple_id IS NULL)"
        )
        owner.exec_driver_sql(f"GRANT SELECT ON {table} TO {RUNTIME_ROLE}")
    try:
        with engine.connect() as reader:
            assert (
                reader.execute(
                    text("SELECT rolbypassrls FROM pg_roles WHERE rolname=current_user")
                ).scalar_one()
                is False
            )
            estimated_before, visible_before = _scan(reader, table)
        record_property("estimated_before", estimated_before)
        record_property("visible_before", visible_before)
        assert estimated_before < visible_before // 20
        with engine.begin() as reader, pytest.raises(DBAPIError, match="requires the table owner"):
            reader.execute(text(SQL))
        with owner_engine.begin() as owner:
            owner.execute(text(SQL))
        with engine.connect() as reader:
            estimated_after, visible_after = _scan(reader, table)
        record_property("estimated_after", estimated_after)
        record_property("visible_after", visible_after)
        assert visible_before == visible_after == 19800
        assert abs(estimated_after - visible_after) <= 100
        with owner_engine.connect() as owner:
            assert set(
                owner.execute(
                    text(
                        "SELECT attname FROM pg_stats WHERE tablename=:table "
                        "AND attname IN ('access_tuple_id','own_access_tuple_id')"
                    ),
                    {"table": table},
                ).scalars()
            ) == {"access_tuple_id", "own_access_tuple_id"}
    finally:
        with owner_engine.begin() as owner:
            owner.exec_driver_sql(f"DROP TABLE {table}")
