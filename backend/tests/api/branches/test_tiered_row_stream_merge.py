"""``open_row_stream`` must merge active files exactly as the whole-table read does.

The streaming read exists because materializing every row as a Python dict
exhausted production's memory and pinned the host's disk-bandwidth cap for
three hours. But a streaming reader that returns the WRONG rows is worse than
the memory problem it fixes, and the failure would be silent: entities built
from resurrected or misaligned rows, not a crash.

The three merge behaviours the whole-table read guarantees, each of which the
batched path re-implements and could therefore get wrong:

- append deltas (several data files, read in order),
- position deletes (addressed by position WITHIN a file, so a file read in
  several batches has to carry a running offset or superseded rows come back),
- files whose schemas disagree (independent commits infer different types for
  the same column).
"""

from __future__ import annotations

import pandas as pd
import pytest
from sqlmodel import Session

from backend.config import settings as global_settings
from backend.core.tables.storage.tiered_read import open_row_stream, read_rows
from backend.core.tables.transactions import commit_append, commit_upsert
from backend.models.projects.projects import Project
from backend.tests.api.admin.duckdb_query_layer_test_helpers import ingest

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def _native_engine(monkeypatch):
    """Pin the NATIVE parquet engine for every test in this file.

    Without this the dev/test environment resolves new tables to Iceberg,
    whose reader materializes the whole table and never touches the spill,
    the per-file delete offsets, the offset-skip arithmetic, or the schema
    conform -- i.e. every line this file exists to cover. The tests passed
    against a branch that was never executed.
    """
    monkeypatch.setattr(global_settings, "iceberg_enabled", False)
    monkeypatch.setattr(global_settings, "new_table_storage_format", "native")


def _append(session: Session, dt, df: pd.DataFrame, key: str) -> None:
    from backend.core.tables.ingestion.core import build_schema_snapshot

    commit_append(
        session,
        datatable_id=dt.id,
        df=df,
        schema_snapshot=build_schema_snapshot(df),
        idempotency_key=key,
        enqueue_compaction=False,
    )
    session.commit()


def _streamed(session: Session, dt, **kwargs) -> list[dict]:
    with open_row_stream(session, dt, **kwargs) as stream:
        return [row for batch in stream.iter_batches() for row in batch]


class TestStreamMatchesMergedRead:
    def test_append_deltas_stream_in_the_same_order(
        self, db_session: Session, project: Project
    ) -> None:
        dt = ingest(
            db_session,
            project,
            pd.DataFrame({"k": ["a0", "a1"], "v": [0, 1]}),
            "stream_merge_append",
        )
        _append(db_session, dt, pd.DataFrame({"k": ["b0", "b1"], "v": [2, 3]}), "m-2")
        _append(db_session, dt, pd.DataFrame({"k": ["c0"], "v": [4]}), "m-3")
        db_session.refresh(dt)

        expected = read_rows(db_session, dt)
        # Batch size deliberately smaller than a file, so a file spans several
        # batches and the cross-batch bookkeeping is exercised.
        assert _streamed(db_session, dt, batch_rows=2) == expected.rows
        assert len(expected.rows) == 5

    def test_position_deletes_do_not_resurrect_across_batches(
        self, db_session: Session, project: Project
    ) -> None:
        """Deletes address rows by position within a file.

        A file read in several batches must offset those positions by the
        batch's start, or superseded rows reappear -- silently, as duplicate
        entities on the next materialization.
        """
        dt = ingest(
            db_session,
            project,
            pd.DataFrame(
                {
                    "ticker": ["AAPL", "AAPL", "MSFT", "NVDA"],
                    "date": [
                        "2026-05-20",
                        "2026-05-21",
                        "2026-05-20",
                        "2026-05-20",
                    ],
                    "close": [198.0, 199.0, 420.0, 1100.0],
                }
            ),
            "stream_merge_deletes",
        )
        dt.pk_columns = ["ticker", "date"]
        db_session.add(dt)
        db_session.commit()
        db_session.refresh(dt)

        commit_upsert(
            db_session,
            datatable_id=dt.id,
            df=pd.DataFrame(
                {
                    "ticker": ["AAPL", "NVDA"],
                    "date": ["2026-05-21", "2026-05-20"],
                    "close": [201.5, 1120.0],
                }
            ),
            schema_snapshot=dt.columns,
            idempotency_key="stream-merge-upsert-1",
            key_columns=["ticker", "date"],
        )
        db_session.commit()
        db_session.refresh(dt)

        expected = read_rows(db_session, dt)
        for batch_rows in (1, 2, 3, 1000):
            assert _streamed(db_session, dt, batch_rows=batch_rows) == expected.rows

        # The superseded values must be gone, not merely reordered.
        closes = sorted(row["close"] for row in expected.rows)
        assert 199.0 not in closes
        assert 1100.0 not in closes

    def test_divergent_file_schemas_stream_identically(
        self, db_session: Session, project: Project
    ) -> None:
        """Independent commits legitimately infer different types.

        An all-null column lands as DOUBLE in one file and INT64 in another;
        the merged read widens them with promote_options="permissive". If the
        batched path skipped that, the same column would reach the consumer as
        two different Python types and hash to two different identity keys.
        """
        dt = ingest(
            db_session,
            project,
            pd.DataFrame({"url": ["p0"], "status_code": [200]}),
            "stream_merge_schema",
        )
        _append(
            db_session,
            dt,
            pd.DataFrame(
                {
                    "url": ["p1", "p2"],
                    "status_code": pd.array([None, None], dtype="float64"),
                }
            ),
            "schema-null-batch",
        )
        db_session.refresh(dt)

        expected = read_rows(db_session, dt)
        streamed = _streamed(db_session, dt, batch_rows=1)

        assert streamed == expected.rows
        assert sorted(row["url"] for row in streamed) == ["p0", "p1", "p2"]
        # One consistent Python type across files, not int in one and float in
        # the other -- identity keys are built from these values.
        types = {type(row["status_code"]) for row in streamed if row["status_code"] is not None}
        assert len(types) == 1

    def test_limit_and_offset_walk_the_merged_set(
        self, db_session: Session, project: Project
    ) -> None:
        """Paging must cross file boundaries the same way the merged read does."""
        dt = ingest(
            db_session,
            project,
            pd.DataFrame({"k": ["a0", "a1"], "v": [0, 1]}),
            "stream_merge_page",
        )
        _append(db_session, dt, pd.DataFrame({"k": ["b0", "b1"], "v": [2, 3]}), "p-2")
        _append(db_session, dt, pd.DataFrame({"k": ["c0", "c1"], "v": [4, 5]}), "p-3")
        db_session.refresh(dt)

        for offset in range(0, 7):
            for limit in (1, 2, 3, 6, 10):
                expected = read_rows(db_session, dt, limit=limit, offset=offset)
                streamed = _streamed(db_session, dt, limit=limit, offset=offset, batch_rows=2)
                assert streamed == expected.rows, (offset, limit)
