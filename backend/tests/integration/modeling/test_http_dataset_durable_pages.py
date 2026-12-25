"""Database-backed resumability tests for paginated HTTP datasets."""

from __future__ import annotations

import json
import uuid
from contextlib import nullcontext
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

import httpx
import pytest
from lodge_egress import _guard
from sqlmodel import Session, func, select

import backend.core.connectors.sources.http_dataset.source as http_dataset_source
from backend.config import settings
from backend.core.connectors.sources.http_dataset.durable_pages import DurablePageRuntime
from backend.core.connectors.sources.http_dataset.source import HttpDatasetSource
from backend.core.tables.duckdb.single import read_datatable_rows
from backend.models.connectors.configs import ConnectorConfig
from backend.models.connectors.stream_states import ConnectorStreamState
from backend.models.file_asset import FileAsset
from backend.models.tables.data_tables import DataTable

# Imported at load, not inside a test: importing the worker package installs
# the worker's process-wide session factory, which would replace the per-test
# one below partway through a test.
from backend.workers import ingest

pytestmark = pytest.mark.integration

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "http_dataset"


@pytest.fixture(autouse=True)
def _table_storage_uses_the_test_database(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Table storage meters its I/O through the process session factory."""
    connection = db_session.connection()
    monkeypatch.setattr(
        "backend.core.db.session._session_factory",
        lambda: Session(bind=connection, join_transaction_mode="create_savepoint"),
    )
    # PyIceberg writes manifests on worker threads. Metering those writes
    # through this test's single savepoint connection corrupts the transaction.
    monkeypatch.setattr(
        "backend.core.tables.iceberg.metered_fileio.resource_operation",
        lambda **_kwargs: nullcontext(),
    )
    monkeypatch.setattr(
        "backend.core.tables.iceberg.metered_fileio.storage_capacity",
        lambda **_kwargs: nullcontext(),
    )
    monkeypatch.setattr(
        "backend.core.tables.iceberg.metered_fileio.storage_release",
        lambda **_kwargs: nullcontext(),
    )


def _runtime(
    *,
    session_factory,
    connector: ConnectorConfig,
    job_id: uuid.UUID | None = None,
) -> DurablePageRuntime:
    return DurablePageRuntime(
        session_factory=session_factory,
        connector=connector,
        job_id=job_id or uuid.uuid4(),
        stream_name="http_dataset",
        display_name="Match games",
        source_path="http_dataset:match-games",
        key_columns=["id"],
        fingerprint="match-games-v1",
        combination_count=1,
        # One row per flush, so every page is committed and checkpointed as
        # soon as it is buffered -- the boundary these tests exercise.
        batch_rows=1,
    )


def test_partial_table_and_cursor_survive_failure_without_page_file_assets(
    db_session: Session,
    session_factory,
    connector: ConnectorConfig,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    monkeypatch.setattr(settings, "object_storage_local_root", str(tmp_path))
    files_before = db_session.scalar(
        select(func.count())
        .select_from(FileAsset)
        .where(FileAsset.project_id == connector.project_id)
    )
    runtime = _runtime(session_factory=session_factory, connector=connector)
    runtime.prepare(None)
    first_checkpoint = runtime.commit_page(
        [{"id": "game-1"}, {"id": "game-2"}],
        downloaded_bytes=2_000,
        next_combination_index=0,
        next_page_index=1,
        next_cursor="cursor-1",
        complete=False,
    )

    db_session.expire_all()
    stored = db_session.get(ConnectorStreamState, (connector.id, "http_dataset"))
    assert stored is not None
    assert stored.state_json == first_checkpoint.as_state()
    table = db_session.scalars(
        select(DataTable).where(
            DataTable.connector_config_id == connector.id,
            DataTable.source_path == "http_dataset:match-games",
        )
    ).one()
    assert table.row_count == 2
    assert runtime.reconcile_progress((0, 0, 0, 0)) == (2, 0, 0, 2)

    def fail_checkpoint(_candidate) -> None:
        raise RuntimeError("simulated checkpoint write failure")

    monkeypatch.setattr(runtime, "persist", fail_checkpoint)
    with pytest.raises(RuntimeError, match="checkpoint write failure"):
        runtime.commit_page(
            [{"id": "game-3"}],
            downloaded_bytes=3_000,
            next_combination_index=1,
            next_page_index=0,
            next_cursor=None,
            complete=True,
        )

    db_session.expire_all()
    table = db_session.get(DataTable, table.id)
    assert table is not None
    assert table.row_count == 3
    stored = db_session.get(ConnectorStreamState, (connector.id, "http_dataset"))
    assert stored is not None
    assert stored.state_json == first_checkpoint.as_state()

    resumed = _runtime(session_factory=session_factory, connector=connector)
    checkpoint = resumed.prepare(stored.state_json)
    assert checkpoint.sync_id == first_checkpoint.sync_id
    assert checkpoint.next_cursor == "cursor-1"
    final_checkpoint = resumed.commit_page(
        [{"id": "game-3"}],
        downloaded_bytes=3_000,
        next_combination_index=1,
        next_page_index=0,
        next_cursor=None,
        complete=True,
    )

    db_session.expire_all()
    table = db_session.get(DataTable, table.id)
    assert table is not None
    rows = read_datatable_rows(db_session, table).rows
    assert sorted(row["id"] for row in rows) == ["game-1", "game-2", "game-3"]
    assert table.row_count == 3
    assert final_checkpoint.complete is True
    files_after = db_session.scalar(
        select(func.count())
        .select_from(FileAsset)
        .where(FileAsset.project_id == connector.project_id)
    )
    assert files_after == files_before

    completed_runtime = _runtime(session_factory=session_factory, connector=connector)
    assert completed_runtime.reconcile_progress((3, 0, 0, 3)) == (0, 0, 0, 0)


@pytest.mark.asyncio
async def test_real_http_rate_limit_resumes_at_committed_cursor(
    db_session: Session,
    session_factory,
    connector: ConnectorConfig,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    monkeypatch.setattr(settings, "object_storage_local_root", str(tmp_path))
    requests: list[str | None] = []
    allow_second_page = False

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            nonlocal allow_second_page
            cursor = self.path.split("after=", 1)[1] if "after=" in self.path else None
            requests.append(cursor)
            if cursor == "cursor-1" and not allow_second_page:
                self.send_response(429)
                self.end_headers()
                return
            payload = (
                {
                    "results": [{"id": "game-1"}],
                    "next": "cursor-1",
                    "padding": "x" * 650,
                }
                if cursor is None
                else {
                    "results": [{"id": "game-2"}],
                    "next": None,
                    "padding": "x" * 650,
                }
            )
            body = json.dumps(payload).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, _format: str, *args) -> None:
            del args

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_port}/games"
    _allow_local_server(monkeypatch)

    def source_for(job_id: uuid.UUID) -> HttpDatasetSource:
        source = HttpDatasetSource(
            {},
            {
                "dataset_url": url,
                "data_format": "json",
                "records_path": "results",
                "output_table_name": "Match games",
                "primary_key": ["id"],
                "max_download_bytes": 1_024,
                "pagination": json.dumps(
                    {
                        "mode": "cursor",
                        "param": "after",
                        "next_cursor_path": "next",
                        "max_pages": 10,
                    }
                ),
            },
        )
        source.bind_runtime(session_factory=session_factory, connector=connector)
        source.bind_sync_job(job_id)
        # Flush every page so the 429 lands after page one is durable.
        assert source._durable_pages is not None
        source._durable_pages._batch_rows = 1
        return source

    try:
        first = source_for(uuid.uuid4())
        first_rows: list[dict] = []
        with pytest.raises(httpx.HTTPStatusError):
            async for record in first.streams()[0].read_records("incremental", {}):
                first_rows.append(record.data)
        assert first_rows == [{"id": "game-1"}]

        db_session.expire_all()
        state_row = db_session.get(ConnectorStreamState, (connector.id, "http_dataset"))
        assert state_row is not None
        allow_second_page = True
        resumed = source_for(uuid.uuid4())
        resumed_rows = [
            record.data
            async for record in resumed.streams()[0].read_records(
                "incremental",
                dict(state_row.state_json),
            )
        ]
        assert resumed_rows == [{"id": "game-2"}]
        assert requests == [None, "cursor-1", "cursor-1"]
        compacted: list[str] = []
        monkeypatch.setattr(
            ingest.compact_datatable_actor,
            "send",
            lambda *, datatable_id: compacted.append(str(datatable_id)),
        )
        details = resumed.finalize_sync(
            session_factory=session_factory,
            connector=connector,
            processed_document_ids=[],
        )
        assert details["http_dataset"]["rows"] == 2
        assert details["http_dataset"]["pages"] == 2
        assert details["http_dataset"]["snapshot_file_ids"] == []
        assert len(compacted) == 1

        db_session.expire_all()
        completed_state = db_session.get(
            ConnectorStreamState,
            (connector.id, "http_dataset"),
        )
        assert completed_state is not None
        assert completed_state.state_json["http_dataset_pages"]["downloaded_bytes"] > 1_024
        table = db_session.scalars(
            select(DataTable).where(
                DataTable.connector_config_id == connector.id,
                DataTable.source_path == resumed.materialized_source_path(resumed.streams()[0]),
            )
        ).one()
        assert sorted(row["id"] for row in read_datatable_rows(db_session, table).rows) == [
            "game-1",
            "game-2",
        ]
        assert (
            db_session.scalar(
                select(func.count())
                .select_from(FileAsset)
                .where(FileAsset.project_id == connector.project_id)
            )
            == 0
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _allow_local_server(monkeypatch: pytest.MonkeyPatch) -> None:
    """Treat 127.0.0.1 as public so a local server can stand in for a public feed."""
    real_is_blocked = _guard.is_blocked_address
    monkeypatch.setattr(http_dataset_source, "_public_url", lambda value: value)
    monkeypatch.setattr(
        _guard,
        "is_blocked_address",
        lambda address: address != "127.0.0.1" and real_is_blocked(address),
    )


def _serve(files: dict[str, bytes]) -> tuple[ThreadingHTTPServer, Thread, list[str]]:
    requested: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            name = self.path.rsplit("/", 1)[1]
            requested.append(name)
            body = files.get(name)
            if body is None:
                self.send_response(404)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/csv")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, _format: str, *args) -> None:
            del args

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread, requested


@pytest.mark.asyncio
async def test_dated_file_drops_land_filtered_and_labelled_in_one_table(
    db_session: Session,
    session_factory,
    connector: ConnectorConfig,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    """A dated CSV feed with a title block: two published days, one not yet."""
    monkeypatch.setattr(settings, "object_storage_local_root", str(tmp_path))
    _allow_local_server(monkeypatch)
    monkeypatch.setattr(
        http_dataset_source,
        "_sync_clock",
        lambda: datetime(2026, 9, 22, 16, 0, tzinfo=timezone.utc),
    )
    server, thread, requested = _serve(
        {
            "20260921_prices.csv": (
                FIXTURES / "miso_20260922_rt_lmp_prelim_excerpt.csv"
            ).read_bytes(),
            "20260922_prices.csv": (
                FIXTURES / "miso_20260922_da_exante_lmp_excerpt.csv"
            ).read_bytes(),
        }
    )
    config = {
        "dataset_url": f"http://127.0.0.1:{server.server_port}/reports/{{date:%Y%m%d}}_prices.csv",
        "data_format": "csv",
        "csv_header_row": 4,
        "output_table_name": "Prices",
        "primary_key": ["market_date", "Node", "Type", "Value"],
        "row_filter": json.dumps({"column": "Node", "pattern": r"(ALTE|AMIL)\..*"}),
        "date_window": json.dumps(
            {
                "timezone": "America/New_York",
                "start_offset_days": -1,
                "end_offset_days": 1,
                "label": "market_date",
                "missing": "skip",
            }
        ),
    }
    monkeypatch.setattr(ingest.compact_datatable_actor, "send", lambda **_kwargs: None)

    async def sync() -> dict:
        source = HttpDatasetSource({}, config)
        source.bind_runtime(session_factory=session_factory, connector=connector)
        source.bind_sync_job(uuid.uuid4())
        db_session.expire_all()
        state_row = db_session.get(ConnectorStreamState, (connector.id, "http_dataset"))
        state = dict(state_row.state_json) if state_row is not None else {}
        rows = [
            record.data async for record in source.streams()[0].read_records("incremental", state)
        ]
        assert len(rows) == 8
        details = source.finalize_sync(
            session_factory=session_factory,
            connector=connector,
            processed_document_ids=[],
        )
        table = db_session.scalars(
            select(DataTable).where(
                DataTable.connector_config_id == connector.id,
                DataTable.source_path == source.materialized_source_path(source.streams()[0]),
            )
        ).one()
        return {"details": details["http_dataset"], "table": table}

    try:
        first = await sync()
        assert requested == ["20260921_prices.csv", "20260922_prices.csv", "20260923_prices.csv"]
        assert first["details"]["rows"] == 8
        assert first["details"]["skipped_dates"] == ["2026-09-23"]
        db_session.expire_all()
        stored = read_datatable_rows(db_session, first["table"]).rows
        # Table columns are stored under sanitized names ("HE 1" -> "he_1").
        assert sorted((row["market_date"], row["node"], row["value"]) for row in stored) == [
            (day, node, value)
            for day in ("2026-09-21", "2026-09-22")
            for node in ("ALTE.ALTE", "AMIL.BGS6")
            for value in ("LMP", "MCC")
        ]
        state = db_session.get(ConnectorStreamState, (connector.id, "http_dataset"))
        assert state is not None
        assert state.state_json["http_dataset_pages"]["skipped"] == ["2026-09-23"]

        # The next sync re-reads the same window and upserts on the dated key:
        # same table, no duplicate rows.
        second = await sync()
        assert second["table"].id == first["table"].id
        db_session.expire_all()
        assert len(read_datatable_rows(db_session, second["table"]).rows) == 8
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
