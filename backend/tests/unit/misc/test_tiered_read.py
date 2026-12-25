"""Tests for datatable tiered-read fall-through.

Pins:

- The transaction tier (DuckDB-on-Parquet) serves whenever a live
  transaction exists.
- When the transaction tier cannot serve the read (no live
  transaction), the helper falls through to the archive blob if one
  is stamped on the row.
- Live-gone-AND-no-archive surfaces as ``TieredReadError``, which the
  endpoint maps to 410 Gone. The data once existed; it's lost; the
  caller needs to know that, not get a generic 500.
- Archive-read failure scrubs the raw backend cause out of the
  caller-facing message so bucket / region / endpoint config can't
  leak into HTTP responses.
"""

from __future__ import annotations

import pandas as pd
import pytest
from sqlmodel import Session

from backend.config import settings as global_settings
from backend.core.tables.ingestion.core import (
    append_table_from_dataframe,
    create_table_from_dataframe,
)
from backend.core.tables.storage.archive import archive_to_parquet
from backend.core.tables.storage.tiered_read import (
    TieredReadError,
    TieredReadResult,
    open_row_stream,
    read_rows,
)
from backend.models.projects.projects import Project

pytestmark = [pytest.mark.unit, pytest.mark.usefixtures("acting_admin")]


@pytest.fixture(autouse=True)
def native_metered_storage(monkeypatch, session_factory, db_session, project):
    monkeypatch.setattr("backend.core.db.session._session_factory", session_factory)
    monkeypatch.setattr(global_settings, "iceberg_enabled", False)
    monkeypatch.setattr(global_settings, "new_table_storage_format", "native")


def _patch_backend(monkeypatch, backend) -> None:
    import backend.modules.object_storage.factory as factory_mod

    monkeypatch.setattr(factory_mod, "get_object_storage", lambda: backend)


def _seed_transaction_table(
    session: Session,
    project: Project,
    *,
    display_name: str,
    df: pd.DataFrame,
):
    """Create + commit a native-engine DataTable, which gives it a
    ``live_transaction_id`` and a parquet blob the transaction tier
    can read."""
    dt = create_table_from_dataframe(
        session,
        project.id,
        display_name,
        df,
        source_filename=f"{display_name}.csv",
    )
    session.commit()
    session.refresh(dt)
    return dt


def _archive_and_drop_transaction(session: Session, dt) -> None:
    """Archive the live rows to parquet, then force the archive tier
    by clearing ``live_transaction_id`` so ``read_rows`` skips tier-1
    and serves ``source="archive"``."""
    archive_to_parquet(session, dt.id)
    session.commit()
    session.refresh(dt)
    assert dt.archived_parquet_key is not None
    dt.live_transaction_id = None
    session.add(dt)
    session.commit()
    session.refresh(dt)


class TestTransactionTier:
    def test_transaction_serves_when_live_transaction_present(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        dt = _seed_transaction_table(
            db_session,
            project,
            display_name="tr_txn",
            df=pd.DataFrame({"id": [1, 2], "name": ["alpha", "beta"]}),
        )

        result = read_rows(db_session, dt)
        assert isinstance(result, TieredReadResult)
        assert result.source == "transaction"
        assert sorted(r["id"] for r in result.rows) == [1, 2]
        assert "id" in result.columns
        assert "name" in result.columns


class TestFallThrough:
    def test_falls_through_to_archive_when_transaction_gone(
        self,
        db_session: Session,
        project: Project,
        tmp_path,
        monkeypatch,
    ) -> None:
        """Archive the live rows, drop the transaction pointer, then
        read should serve the archive."""
        from backend.modules.object_storage.local import LocalFilesystemBackend

        backend = LocalFilesystemBackend(tmp_path)
        _patch_backend(monkeypatch, backend)
        dt = _seed_transaction_table(
            db_session,
            project,
            display_name="tr_drop",
            df=pd.DataFrame({"id": [1, 2], "name": ["alpha", "beta"]}),
        )
        _archive_and_drop_transaction(db_session, dt)

        result = read_rows(db_session, dt)
        assert result.source == "archive"
        assert len(result.rows) == 2
        assert sorted(r["id"] for r in result.rows) == [1, 2]

    def test_limit_applied_after_fall_through(
        self,
        db_session: Session,
        project: Project,
        tmp_path,
        monkeypatch,
    ) -> None:
        from backend.modules.object_storage.local import LocalFilesystemBackend

        backend = LocalFilesystemBackend(tmp_path)
        _patch_backend(monkeypatch, backend)
        dt = _seed_transaction_table(
            db_session,
            project,
            display_name="tr_lim_arc",
            df=pd.DataFrame({"id": list(range(5)), "name": [f"r{i}" for i in range(5)]}),
        )
        _archive_and_drop_transaction(db_session, dt)

        result = read_rows(db_session, dt, limit=3)
        assert result.source == "archive"
        assert len(result.rows) == 3


class TestErrorPaths:
    def test_no_archive_no_transaction_raises_tiered_read_error(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        """The data-loss case: no live transaction AND no archive
        exists. The helper raises TieredReadError so the endpoint can
        return 410 Gone (semantically: the data once existed and is no
        longer available). Without this distinction the caller can't
        tell "lost forever" from "transient backend hiccup"."""
        dt = _seed_transaction_table(
            db_session,
            project,
            display_name="tr_lost",
            df=pd.DataFrame({"id": [1], "name": ["a"]}),
        )
        # Clear the live transaction without archiving.
        dt.live_transaction_id = None
        db_session.add(dt)
        db_session.commit()
        db_session.refresh(dt)

        with pytest.raises(TieredReadError, match="row data has been lost"):
            read_rows(db_session, dt)

    def test_archive_failure_after_fall_through_scrubs_raw_cause(
        self,
        db_session: Session,
        project: Project,
        tmp_path,
        monkeypatch,
    ) -> None:
        """When there is no live transaction AND the archive read also
        fails (missing blob, corrupted backend), the TieredReadError
        message must NOT carry raw exception text from pyarrow / boto3
        — those leak bucket / region / endpoint configuration to the
        HTTP response body. Pin the scrubbing posture so a future
        refactor that switches to ``str(exc)`` ships a failing test
        before reaching prod."""
        from backend.modules.object_storage.local import LocalFilesystemBackend

        backend = LocalFilesystemBackend(tmp_path)
        _patch_backend(monkeypatch, backend)

        dt = _seed_transaction_table(
            db_session,
            project,
            display_name="tr_arc_lost",
            df=pd.DataFrame({"id": [1], "name": ["a"]}),
        )
        # Stamp an archive key on the row but never write the blob —
        # read_parquet_archive will raise. Clear the transaction so the
        # read falls through to the (broken) archive.
        dt.archived_parquet_key = (
            f"datatables/{project.id}/{dt.id}/transactions/secret-bucket-leak.parquet"
        )
        dt.live_transaction_id = None
        db_session.add(dt)
        db_session.commit()
        db_session.refresh(dt)

        with pytest.raises(TieredReadError) as excinfo:
            read_rows(db_session, dt)
        # Generic message only; raw cause stays in __cause__ for
        # server-side log inspection.
        assert "secret-bucket-leak" not in str(excinfo.value)
        assert excinfo.value.__cause__ is not None


class TestRowStreaming:
    """``open_row_stream`` must be a drop-in twin of ``read_rows``.

    Pinned to the NATIVE parquet engine: the dev/test environment resolves new
    tables to Iceberg, whose reader materializes the whole table and skips the
    spill, the per-file delete offsets, and the schema conform -- so without
    this these tests passed against a branch they never executed.

    It exists so a caller never holds a whole table of Python dicts: a
    ``read_rows`` of a large, wide table can exhaust the host's memory. Streaming only helps if
    the streamed rows are indistinguishable from the materialized ones, so
    these pin equivalence rather than mechanics.
    """

    def test_streamed_rows_equal_the_materialized_rows(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        df = pd.DataFrame({"id": list(range(50)), "name": [f"n{i}" for i in range(50)]})
        dt = _seed_transaction_table(db_session, project, display_name="tr_stream_eq", df=df)

        materialized = read_rows(db_session, dt)
        with open_row_stream(db_session, dt, batch_rows=7) as stream:
            streamed = [row for batch in stream.iter_batches() for row in batch]
            columns = stream.columns
            counted = stream.row_count
            snapshot_token = stream.snapshot_token

        assert streamed == materialized.rows
        assert columns == materialized.columns
        assert counted == len(materialized.rows)
        assert snapshot_token == f"transaction:{dt.live_transaction_id}"

    def test_explicit_transaction_token_uses_the_pinned_argument_not_live_pointer(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        dt = _seed_transaction_table(
            db_session,
            project,
            display_name="tr_stream_pinned_token",
            df=pd.DataFrame({"id": [1], "name": ["pinned"]}),
        )
        pinned_transaction_id = dt.live_transaction_id
        assert pinned_transaction_id is not None
        append_table_from_dataframe(
            db_session,
            datatable_id=dt.id,
            project_id=project.id,
            df=pd.DataFrame({"id": [2], "name": ["new live row"]}),
            content_hash="pinned-token-new-live-transaction",
        )
        db_session.commit()
        db_session.refresh(dt)
        assert dt.live_transaction_id != pinned_transaction_id

        with open_row_stream(db_session, dt, transaction_id=pinned_transaction_id) as stream:
            assert stream.snapshot_token == f"transaction:{pinned_transaction_id}"
            assert [row for batch in stream.iter_batches() for row in batch] == [
                {"id": 1, "name": "pinned"}
            ]

    def test_batches_respect_the_row_ceiling(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        df = pd.DataFrame({"id": list(range(50))})
        dt = _seed_transaction_table(db_session, project, display_name="tr_stream_batch", df=df)

        with open_row_stream(db_session, dt, batch_rows=7) as stream:
            sizes = [len(batch) for batch in stream.iter_batches()]

        # The point of the whole change: no batch may exceed the ceiling, or
        # peak memory is unbounded again.
        assert sizes and max(sizes) <= 7
        assert sum(sizes) == 50

    def test_a_second_pass_sees_the_same_rows_in_the_same_order(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        """Row indices must be stable across passes.

        Materialization plans in one pass (counting rows, folding identities)
        and emits in a second, and its relationship structures are keyed by
        global row index. If pass B saw a different snapshot than pass A, rows
        would silently attach to another row's relationship targets -- data
        corruption, not a crash.
        """
        df = pd.DataFrame({"id": list(range(30)), "name": [f"n{i}" for i in range(30)]})
        dt = _seed_transaction_table(db_session, project, display_name="tr_stream_twice", df=df)

        with open_row_stream(db_session, dt, batch_rows=4) as stream:
            first = [row for batch in stream.iter_batches() for row in batch]
            second = [row for batch in stream.iter_batches() for row in batch]

        assert first == second
        assert [row["id"] for row in first] == list(range(30))

    def test_limit_and_offset_match_the_materialized_read(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        df = pd.DataFrame({"id": list(range(40))})
        dt = _seed_transaction_table(db_session, project, display_name="tr_stream_slice", df=df)

        expected = read_rows(db_session, dt, limit=10, offset=5)
        with open_row_stream(db_session, dt, limit=10, offset=5, batch_rows=3) as stream:
            streamed = [row for batch in stream.iter_batches() for row in batch]
            counted = stream.row_count

        assert streamed == expected.rows
        assert counted == 10

    def test_archive_tier_streams_too(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        """The cold tier has no batched reader, but the API must not change.

        Callers get the same shape whichever tier serves them; only the
        memory profile differs.
        """
        df = pd.DataFrame({"id": [1, 2, 3], "name": ["a", "b", "c"]})
        dt = _seed_transaction_table(db_session, project, display_name="tr_stream_archive", df=df)
        _archive_and_drop_transaction(db_session, dt)

        with open_row_stream(db_session, dt, batch_rows=2) as stream:
            streamed = [row for batch in stream.iter_batches() for row in batch]
            source = stream.source
            snapshot_token = stream.snapshot_token

        assert source == "archive"
        assert snapshot_token == f"archive:{dt.archived_parquet_key}"
        assert sorted(row["id"] for row in streamed) == [1, 2, 3]

    def test_row_filter_applies_on_both_tiers_with_agreeing_readers(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        """A filtered stream is the unfiltered stream minus rejected rows, on
        the transaction tier (Arrow mask) and the archive tier (dict filter)
        alike, and its narrow readers address the same filtered positions."""
        df = pd.DataFrame(
            {
                "id": list(range(12)),
                "side": ["offense", "defense"] * 6,
                "score": [float(i) if i % 5 else None for i in range(12)],
            }
        )
        dt = _seed_transaction_table(db_session, project, display_name="tr_stream_filter", df=df)
        predicates = {"side": lambda value: value == "offense", "missing": lambda v: v is None}

        def _read(tier: str) -> None:
            with open_row_stream(db_session, dt, batch_rows=5) as stream:
                assert stream.source == tier
                unfiltered = [row for batch in stream.iter_batches() for row in batch]
            expected = [row for row in unfiltered if row["side"] == "offense"]
            with open_row_stream(db_session, dt, batch_rows=5, row_filter=predicates) as stream:
                filtered = [row for batch in stream.iter_batches() for row in batch]
                narrow = [
                    values
                    for batch in stream.iter_columns(["score", "missing", "id"])
                    for values in batch
                ]
                picked = stream.take_rows([5, 0])
                counted = stream.row_count
            assert filtered == expected
            assert counted == len(unfiltered)
            assert narrow == [(row["score"], None, row["id"]) for row in expected]
            assert picked == [expected[0], expected[5]]

        _read("transaction")
        _archive_and_drop_transaction(db_session, dt)
        _read("archive")

    def test_lost_data_still_raises_before_any_row_is_yielded(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        """Resolution failures must surface at open, not mid-iteration.

        A caller that had already consumed rows cannot fall back to another
        tier, which is why the stream resolves eagerly.
        """
        dt = _seed_transaction_table(
            db_session,
            project,
            display_name="tr_stream_lost",
            df=pd.DataFrame({"id": [1]}),
        )
        dt.live_transaction_id = None
        db_session.add(dt)
        db_session.commit()
        db_session.refresh(dt)

        with pytest.raises(TieredReadError):
            with open_row_stream(db_session, dt) as stream:
                stream.columns

    def test_a_blob_outage_falls_through_to_the_archive(
        self,
        db_session: Session,
        project: Project,
        monkeypatch,
    ) -> None:
        """An unreadable transaction blob must reach tier 2, not escape.

        The spill path raises ``ParquetIOError`` (a plain Exception) where the
        whole-table read raised ``BlobUnavailableError``. Only the latter is
        the signal ``tiered_read`` accepts as "this tier cannot serve the
        read", so an untranslated error silently killed the archive
        fall-through that is the entire reason this module exists -- turning a
        transient object-storage hiccup into a hard failure, and a
        pinned-transaction read's 410 into a 500.
        """
        dt = _seed_transaction_table(
            db_session,
            project,
            display_name="tr_stream_outage",
            df=pd.DataFrame({"id": [1, 2], "name": ["alpha", "beta"]}),
        )
        from backend.core.tables.storage import archive as archive_mod

        archive_mod.archive_to_parquet(db_session, dt.id)
        db_session.commit()
        db_session.refresh(dt)
        assert dt.archived_parquet_key is not None
        assert dt.live_transaction_id is not None

        import backend.core.tables.duckdb.storage as storage_mod
        from backend.core.tables.storage.parquet import ParquetIOError

        def _explode(*_args, **_kwargs):
            raise ParquetIOError("simulated object-storage outage")

        monkeypatch.setattr(
            "backend.core.tables.storage.parquet.fetch_parquet_blob_to_path", _explode
        )
        assert storage_mod is not None

        with open_row_stream(db_session, dt) as stream:
            rows = [row for batch in stream.iter_batches() for row in batch]
            source = stream.source

        assert source == "archive"
        assert sorted(row["id"] for row in rows) == [1, 2]
