from __future__ import annotations

import asyncio
from typing import Any, AsyncIterator, ClassVar

from sqlmodel import Session

from backend.core.connectors.runtime.stream_reader import StreamReader
from backend.core.connectors.sources.base import Source, StateMode, Stream, StreamRecord, SyncMode
from backend.models.access.users import User
from backend.models.base import utcnow
from backend.models.connectors.configs import ConnectorConfig
from backend.models.connectors.stream_states import ConnectorStreamState
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.transactions import DataTableTransaction


class _Ops:
    def __enter__(self) -> "_Ops":
        return self

    def __exit__(self, *args: object) -> bool:
        return False

    def update_progress(self, **kwargs: object) -> None:
        del kwargs

    def update_metrics(self, metrics: dict[str, Any]) -> None:
        del metrics


class _CaptureStream(Stream):
    name: ClassVar[str] = "PLTR"
    primary_key: ClassVar[list[str]] = ["ticker", "date"]
    cursor_field: ClassVar[str] = "date"
    state_mode: ClassVar[StateMode] = "internal"
    emit_documents: ClassVar[bool] = False

    def __init__(self) -> None:
        self.seen_states: list[dict[str, Any]] = []

    async def read_records(
        self,
        sync_mode: SyncMode,
        stream_state: dict[str, Any] | None = None,
    ) -> AsyncIterator[StreamRecord]:
        assert sync_mode == SyncMode.INCREMENTAL
        self.seen_states.append(dict(stream_state or {}))
        yield StreamRecord(data={"ticker": "PLTR", "date": "2026-05-01", "close": 101.0})
        yield StreamRecord(data={"ticker": "PLTR", "date": "2026-05-06", "close": 106.0})

    def get_updated_state(
        self,
        current_stream_state: dict[str, Any] | None,
        latest_record_data: dict[str, Any],
    ) -> dict[str, Any]:
        del current_stream_state
        return {"date": latest_record_data["date"]}


class _MaterializingSource(Source):
    connector_type: ClassVar[str] = "fake_tabular"

    def __init__(self, source_path: str | None) -> None:
        super().__init__(credentials={}, config={})
        self._source_path = source_path

    def check_connection(self) -> tuple[bool, str | None]:
        return True, None

    def streams(self) -> list[Stream]:
        return []

    def materialized_source_path(self, stream: Stream) -> str | None:
        del stream
        return self._source_path

    @classmethod
    def spec(cls) -> Any:
        raise NotImplementedError


def _seed_connector(db_session: Session) -> ConnectorConfig:
    user = User(email="owner@example.com", display_name="Owner")
    db_session.add(user)
    db_session.flush()

    project = Project(name="Stocks", owner_id=user.id)
    db_session.add(project)
    db_session.flush()

    connector = ConnectorConfig(
        project_id=project.id,
        connector_type="fake_tabular",
        display_name="Stocks",
        credentials_encrypted="{}",
        config_json={},
    )
    db_session.add(connector)
    db_session.commit()
    return connector


def _seed_stream_state(db_session: Session, connector: ConnectorConfig) -> None:
    db_session.add(
        ConnectorStreamState(
            connector_id=connector.id,
            stream_name="PLTR",
            state_json={"date": "2026-05-04"},
        )
    )
    db_session.commit()


def _seed_transaction_backed_table(db_session: Session, connector: ConnectorConfig) -> None:
    table = DataTable(
        project_id=connector.project_id,
        display_name="PLTR",
        pg_table_name="data_test_pltr_live",
        columns=[{"name": "ticker", "type": "TEXT"}, {"name": "date", "type": "TEXT"}],
        row_count=21,
        connector_config_id=connector.id,
        source_path="fake:PLTR",
    )
    db_session.add(table)
    db_session.flush()

    transaction = DataTableTransaction(
        datatable_id=table.id,
        transaction_type="snapshot",
        parquet_object_key="tests/pltr.parquet",
        row_count=21,
        committed_at=utcnow(),
        schema_snapshot=table.columns,
        idempotency_key="seed",
    )
    db_session.add(transaction)
    db_session.flush()

    table.live_transaction_id = transaction.id
    db_session.add(table)
    db_session.commit()


def _reader(
    *,
    connector: ConnectorConfig,
    source: Source,
    session_factory: Any,
) -> StreamReader:
    return StreamReader(
        source=source,
        connector=connector,
        pipeline=object(),
        session_factory=session_factory,
        loop=None,
    )


def test_reader_forces_full_bootstrap_for_legacy_materialized_table(
    db_session: Session,
    session_factory: Any,
) -> None:
    connector = _seed_connector(db_session)
    _seed_stream_state(db_session, connector)
    db_session.add(
        DataTable(
            project_id=connector.project_id,
            display_name="PLTR",
            pg_table_name="data_test_pltr",
            columns=[{"name": "ticker", "type": "TEXT"}, {"name": "date", "type": "TEXT"}],
            row_count=21,
            connector_config_id=connector.id,
            source_path="fake:PLTR",
        )
    )
    db_session.commit()

    stream = _CaptureStream()
    reader = _reader(
        connector=connector,
        source=_MaterializingSource("fake:PLTR"),
        session_factory=session_factory,
    )

    result = asyncio.run(reader.read_stream(stream, lambda total: _Ops()))

    assert stream.seen_states == [{}]
    assert result.processed == 2
    assert result.reconciliation == {"transaction_bootstrap_full_refresh": 1}
    assert result.pending_stream_states == {"PLTR": {"date": "2026-05-06"}}
    state = db_session.get(ConnectorStreamState, (connector.id, "PLTR"))
    assert state is not None
    assert state.state_json == {"date": "2026-05-04"}

    reader.persist_pending_stream_states(result.pending_stream_states)
    assert state.state_json == {"date": "2026-05-06"}


def test_reader_defers_materialized_cursor_until_finalize_succeeds(
    db_session: Session,
    session_factory: Any,
) -> None:
    connector = _seed_connector(db_session)
    _seed_stream_state(db_session, connector)
    _seed_transaction_backed_table(db_session, connector)

    stream = _CaptureStream()
    reader = _reader(
        connector=connector,
        source=_MaterializingSource("fake:PLTR"),
        session_factory=session_factory,
    )

    result = asyncio.run(reader.read_stream(stream, lambda total: _Ops()))

    assert stream.seen_states == [{"date": "2026-05-04"}]
    assert result.processed == 2
    assert result.reconciliation == {}
    assert result.pending_stream_states == {"PLTR": {"date": "2026-05-06"}}
    state = db_session.get(ConnectorStreamState, (connector.id, "PLTR"))
    assert state is not None
    assert state.state_json == {"date": "2026-05-04"}


def test_reader_forces_full_bootstrap_when_materialization_enabled_after_cursor(
    db_session: Session,
    session_factory: Any,
) -> None:
    connector = _seed_connector(db_session)
    _seed_stream_state(db_session, connector)

    stream = _CaptureStream()
    reader = _reader(
        connector=connector,
        source=_MaterializingSource("fake:PLTR"),
        session_factory=session_factory,
    )

    result = asyncio.run(reader.read_stream(stream, lambda total: _Ops()))

    assert stream.seen_states == [{}]
    assert result.processed == 2
    assert result.reconciliation == {"transaction_bootstrap_full_refresh": 1}
    assert result.pending_stream_states == {"PLTR": {"date": "2026-05-06"}}
    state = db_session.get(ConnectorStreamState, (connector.id, "PLTR"))
    assert state is not None
    assert state.state_json == {"date": "2026-05-04"}


def test_reader_persists_non_materialized_cursor_immediately(
    db_session: Session,
    session_factory: Any,
) -> None:
    connector = _seed_connector(db_session)
    _seed_stream_state(db_session, connector)

    stream = _CaptureStream()
    reader = _reader(
        connector=connector,
        source=_MaterializingSource(None),
        session_factory=session_factory,
    )

    result = asyncio.run(reader.read_stream(stream, lambda total: _Ops()))

    assert stream.seen_states == [{"date": "2026-05-04"}]
    assert result.processed == 2
    assert result.reconciliation == {}
    assert result.pending_stream_states == {}
    state = db_session.get(ConnectorStreamState, (connector.id, "PLTR"))
    assert state is not None
    assert state.state_json == {"date": "2026-05-06"}
