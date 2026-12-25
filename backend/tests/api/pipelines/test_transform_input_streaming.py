"""Transform input staging must not scale its memory with table size.

Two defects made a 400-row table of fetched web pages unloadable:

- ``stage_inputs_to_tmpdir`` called ``read_datatable_arrow`` and then wrote the
  result, so every active file's decoded table and the concatenated copy were
  live at once — roughly 2x the table's uncompressed size in the API container.
- The runner subprocess got a flat ``RLIMIT_AS`` of 1 GB regardless of input.
  ``pd.read_parquet`` holds the Arrow table and the pandas copy simultaneously,
  and RLIMIT_AS bounds *virtual* address space, which pyarrow and numpy reserve
  far beyond what they touch. A 248 MB table of markdown died inside the loader
  with ArrowMemoryError, at ``failure_stage="input_load"``, before any user
  code ran.

The streamed writer also has to preserve what the merged read already
guaranteed: append deltas, position deletes, and files whose schemas disagree.
"""

from __future__ import annotations

import pandas as pd
import pyarrow.parquet as pq
import pytest
from sqlmodel import Session

from backend.core.tables.duckdb import read_datatable_arrow, write_datatable_parquet
from backend.core.tables.transactions import commit_append, commit_upsert
from backend.core.transforms.execution.runner_memory import runner_memory_mb_for_inputs
from backend.models.projects.projects import Project
from backend.tests.api.admin.duckdb_query_layer_test_helpers import ingest

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def native_multifile_storage(monkeypatch: pytest.MonkeyPatch) -> None:
    """Exercise the native append-file stream that these cases measure."""
    from backend.config import settings

    monkeypatch.setattr(settings, "new_table_storage_format", "native")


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
    session.refresh(dt)


class TestStreamedWriteMatchesMergedRead:
    """The streamed writer is a drop-in for read-then-write. If the two ever
    disagree, staging silently feeds transforms different data than SQL sees."""

    def test_append_built_table_round_trips(
        self, db_session: Session, project: Project, tmp_path
    ) -> None:
        dt = ingest(
            db_session,
            project,
            pd.DataFrame({"url": ["p0", "p1"], "status_code": [200, 200]}),
            "stream_append",
        )
        db_session.refresh(dt)
        _append(
            db_session,
            dt,
            pd.DataFrame({"url": ["p2", "p3"], "status_code": [404, 200]}),
            "stream-1",
        )
        _append(
            db_session, dt, pd.DataFrame({"url": ["p4"], "status_code": [500]}), "stream-2"
        )

        dest = tmp_path / "staged.parquet"
        stats = write_datatable_parquet(db_session, dt, dest, scratch_dir=tmp_path)
        written = pq.read_table(dest)
        merged = read_datatable_arrow(db_session, dt)

        assert stats.rows == 5
        assert stats.source_files == 3
        assert written.num_rows == merged.num_rows == 5
        assert sorted(written.column("url").to_pylist()) == ["p0", "p1", "p2", "p3", "p4"]

    def test_divergent_batch_types_are_unified(
        self, db_session: Session, project: Project, tmp_path
    ) -> None:
        """An all-null batch lands DOUBLE where a populated batch landed INT64.
        A single ParquetWriter fixes its schema at open, so the streamed path
        has to conform every batch or it cannot write the table at all."""
        dt = ingest(
            db_session,
            project,
            pd.DataFrame({"url": ["p0"], "status_code": [200]}),
            "stream_mixed_types",
        )
        db_session.refresh(dt)
        _append(
            db_session,
            dt,
            pd.DataFrame(
                {"url": ["p1", "p2"], "status_code": pd.array([None, None], dtype="float64")}
            ),
            "stream-null-batch",
        )

        dest = tmp_path / "mixed.parquet"
        stats = write_datatable_parquet(db_session, dt, dest, scratch_dir=tmp_path)
        written = pq.read_table(dest)

        assert stats.rows == 3
        assert written.num_rows == 3
        assert sorted(written.column("url").to_pylist()) == ["p0", "p1", "p2"]
        assert written.schema.field("status_code").type == "double"

    def test_position_deletes_are_applied(
        self, db_session: Session, project: Project, tmp_path
    ) -> None:
        """Deletes address rows by position WITHIN a file. Streaming reads a
        file in several batches, so the running position has to be tracked
        across batches or an upsert's superseded rows come back."""
        dt = ingest(
            db_session,
            project,
            pd.DataFrame(
                {
                    "ticker": ["AAPL", "AAPL", "MSFT"],
                    "date": ["2026-05-20", "2026-05-21", "2026-05-20"],
                    "close": [198.0, 199.0, 420.0],
                }
            ),
            "stream_upsert",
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
            idempotency_key="stream-upsert-1",
            key_columns=["ticker", "date"],
        )
        db_session.commit()
        db_session.refresh(dt)

        dest = tmp_path / "upsert.parquet"
        write_datatable_parquet(db_session, dt, dest, scratch_dir=tmp_path)
        rows = pq.read_table(dest).to_pylist()
        got = {(r["ticker"], r["date"]): r["close"] for r in rows}

        assert got == {
            ("AAPL", "2026-05-20"): 198.0,
            ("AAPL", "2026-05-21"): 201.5,
            ("MSFT", "2026-05-20"): 420.0,
            ("NVDA", "2026-05-20"): 1120.0,
        }

    def test_row_cap_is_honoured(
        self, db_session: Session, project: Project, tmp_path
    ) -> None:
        dt = ingest(
            db_session,
            project,
            pd.DataFrame({"n": list(range(10))}),
            "stream_rowcap",
        )
        db_session.refresh(dt)
        _append(db_session, dt, pd.DataFrame({"n": list(range(10, 20))}), "cap-1")

        dest = tmp_path / "capped.parquet"
        stats = write_datatable_parquet(db_session, dt, dest, row_cap=12, scratch_dir=tmp_path)

        assert stats.rows == 12
        assert pq.read_table(dest).num_rows == 12

    def test_small_batch_target_still_produces_every_row(
        self, db_session: Session, project: Project, tmp_path
    ) -> None:
        """Force many tiny batches so the batching + conform + delete-position
        logic is exercised across batch boundaries rather than in one shot."""
        dt = ingest(
            db_session,
            project,
            pd.DataFrame({"n": list(range(50)), "label": [f"r{i}" for i in range(50)]}),
            "stream_tiny_batches",
        )
        db_session.refresh(dt)

        dest = tmp_path / "tiny.parquet"
        stats = write_datatable_parquet(
            db_session, dt, dest, scratch_dir=tmp_path, target_batch_bytes=1
        )
        written = pq.read_table(dest)

        assert stats.rows == 50
        assert written.num_rows == 50
        assert written.column("n").to_pylist() == list(range(50))


class TestRunnerMemoryScalesWithInput:
    """The flat 1 GB cap is what killed a 250 MB table inside pd.read_parquet."""

    def test_tiny_input_still_gets_working_room(self) -> None:
        """A simulation over a few MB of flight legs ran out of memory when
        sized from input alone (~100 MB above the import baseline)."""
        got = runner_memory_mb_for_inputs(2 * 1024 * 1024, requested_mb=1024)
        assert got == 1024 + 1024

    def test_document_sized_input_clears_the_measured_failure_floor(self) -> None:
        """248 MB is the real measured size of one batch of fetched web pages.

        Measured in the API image, a 250 MB table of that shape needs ~2560 MB
        of RLIMIT_AS to survive ``pd.read_parquet``: 1024, 1536 and 2048 MB all
        raise. The computed limit has to clear that floor, not merely exceed
        the old default — an earlier calibration returned 1632 MB, which is
        above 1024 and still fails.
        """
        got = runner_memory_mb_for_inputs(248 * 1024 * 1024, requested_mb=1024)
        assert got == 1024 + 8 * 248
        assert got >= 2560, "below the measured floor for a 250MB document table"

    def test_never_returns_less_than_requested(self) -> None:
        assert runner_memory_mb_for_inputs(0, requested_mb=2048) == 2048

    def test_bounded_by_the_configured_ceiling(self, monkeypatch) -> None:
        from backend.config import settings

        monkeypatch.setattr(settings, "transform_runner_max_memory_mb", 2048)
        assert runner_memory_mb_for_inputs(100 * 1024 * 1024 * 1024, requested_mb=1024) == 2048

    def test_ceiling_never_undercuts_an_explicit_request(self, monkeypatch) -> None:
        """A caller asking for more than the ceiling is honoured rather than
        silently shrunk — shrinking would reintroduce the original bug."""
        from backend.config import settings

        monkeypatch.setattr(settings, "transform_runner_max_memory_mb", 512)
        assert runner_memory_mb_for_inputs(10 * 1024 * 1024 * 1024, requested_mb=4096) == 4096

    def test_row_cap_skips_fetching_files_past_the_cap(
        self, db_session: Session, project: Project, tmp_path, monkeypatch
    ) -> None:
        """Capping must not still pay to transfer every blob.

        Counts actual fetches rather than asserting on the row count, which
        would pass just as happily if all six files were downloaded and then
        thrown away.
        """
        import backend.core.tables.storage.parquet as parquet_mod

        dt = ingest(db_session, project, pd.DataFrame({"n": [0, 1]}), "stream_cap_skip")
        db_session.refresh(dt)
        for b in range(5):
            _append(
                db_session,
                dt,
                pd.DataFrame({"n": [10 * (b + 1), 10 * (b + 1) + 1]}),
                f"cap-skip-{b}",
            )

        fetches: list[str] = []
        real = parquet_mod.fetch_parquet_blob_to_path

        def counting_fetch(key, dest):
            fetches.append(key)
            return real(key, dest)

        monkeypatch.setattr(parquet_mod, "fetch_parquet_blob_to_path", counting_fetch)

        dest = tmp_path / "capskip.parquet"
        stats = write_datatable_parquet(
            db_session, dt, dest, row_cap=3, scratch_dir=tmp_path
        )

        assert stats.rows == 3
        # 6 active files of 2 rows each; a cap of 3 needs only the first two.
        assert len(fetches) == 2, f"fetched {len(fetches)} files for a 3-row cap"

    def test_spill_files_are_cleaned_up(
        self, db_session: Session, project: Project, tmp_path
    ) -> None:
        dt = ingest(db_session, project, pd.DataFrame({"n": [1, 2]}), "stream_cleanup")
        db_session.refresh(dt)
        _append(db_session, dt, pd.DataFrame({"n": [3, 4]}), "cleanup-1")

        dest = tmp_path / "clean.parquet"
        write_datatable_parquet(db_session, dt, dest, scratch_dir=tmp_path)

        leftovers = list(tmp_path.glob(".stage_src_*"))
        assert leftovers == [], f"spill files left behind: {leftovers}"
