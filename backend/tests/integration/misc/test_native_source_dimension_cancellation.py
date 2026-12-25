"""Cooperative cancellation coverage for native relationship dimensions."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import pyarrow as pa
import pytest
from sqlmodel import Session

from backend.modules.ontology.tabular_mapping.materialization import (
    native_dimension_load,
    native_source_dimension,
)
from backend.tests.integration.misc.native_source_dimension_support import (
    NativeStore,
    entity,
    load,
    project_fixture,
    scope,
    scratch_row,
    session_fixture,
    source,
)

pytestmark = pytest.mark.integration


class _Cancelled(RuntimeError):
    pass


class _TrackedResult:
    def __init__(self, result: Any) -> None:
        self._result = result
        self.fetch_count = 0

    @property
    def closed(self) -> bool:
        return bool(self._result.closed)

    def yield_per(self, size: int) -> _TrackedResult:
        self._result.yield_per(size)
        return self

    def fetchmany(self, size: int) -> list[Any]:
        self.fetch_count += 1
        return self._result.fetchmany(size)

    def close(self) -> None:
        self._result.close()


@pytest.fixture
def db_session() -> Iterator[Session]:
    yield from session_fixture()


@pytest.fixture
def project() -> SimpleNamespace:
    return project_fixture()


def _track_streaming_results(
    session: Session, monkeypatch: pytest.MonkeyPatch
) -> list[_TrackedResult]:
    opened: list[_TrackedResult] = []
    execute = session.execute

    def track_execute(statement: Any, *args: Any, **kwargs: Any) -> Any:
        result = execute(statement, *args, **kwargs)
        if statement.get_execution_options().get("stream_results"):
            tracked = _TrackedResult(result)
            opened.append(tracked)
            return tracked
        return result

    monkeypatch.setattr(session, "execute", track_execute)
    return opened


def test_cancellation_after_first_load_stops_next_fetch_and_closes_cursor(
    db_session: Session,
    project: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _datatable, mapping, _run, scratch = scope(db_session, project)
    for ordinal in range(4):
        endpoint = entity(db_session, project, f"entity-{ordinal}")
        scratch_row(
            scratch,
            ordinal=ordinal,
            row_key=f"row-{ordinal}",
            entity_id=endpoint.id,
            contribution_id=uuid.uuid4(),
            identity_filter={"gameid": ordinal},
        )
    db_session.commit()
    monkeypatch.setattr(native_source_dimension, "_PAGE", 2)
    monkeypatch.setattr(native_dimension_load, "_PAGE", 2)
    opened = _track_streaming_results(db_session, monkeypatch)
    probes = 0

    def cancel_after_load() -> None:
        nonlocal probes
        probes += 1
        if probes == 2:
            raise _Cancelled

    timings: dict[str, float] = {}
    rows = source(
        pa.table({"gameid": pa.array(range(4), type=pa.int64())}),
        timings,
        probe=cancel_after_load,
    )

    with pytest.raises(_Cancelled):
        load(
            rows,
            scratch=scratch,
            mapping=mapping,
            project=project,
            identity_columns=["gameid"],
        )

    assert probes == 2
    assert len(opened) == 1
    assert opened[0].fetch_count == 1
    assert opened[0].closed
    assert "runtime.relationship_source_dimension.arrow_load" in timings
    assert "runtime.relationship_source_dimension_legacy_fallback" not in timings
    assert "runtime.relationship_source_dimension_scratch_fastpath" not in timings


def test_preexisting_cancellation_stops_before_first_fetch_and_closes_cursor(
    db_session: Session,
    project: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _datatable, mapping, _run, scratch = scope(db_session, project)
    endpoint = entity(db_session, project, "entity")
    scratch_row(
        scratch,
        ordinal=0,
        row_key="row-0",
        entity_id=endpoint.id,
        contribution_id=uuid.uuid4(),
        identity_filter={"gameid": 0},
    )
    db_session.commit()
    opened = _track_streaming_results(db_session, monkeypatch)

    def cancel_before_fetch() -> None:
        raise _Cancelled

    rows = source(
        pa.table({"gameid": pa.array([0], type=pa.int64())}),
        {},
        probe=cancel_before_fetch,
    )

    with pytest.raises(_Cancelled):
        load(
            rows,
            scratch=scratch,
            mapping=mapping,
            project=project,
            identity_columns=["gameid"],
        )

    assert len(opened) == 1
    assert opened[0].fetch_count == 0
    assert opened[0].closed


def test_empty_input_checks_terminal_probe_and_closes_cursor(
    db_session: Session,
    project: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _datatable, mapping, _run, scratch = scope(db_session, project)
    db_session.commit()
    opened = _track_streaming_results(db_session, monkeypatch)
    probes = 0

    def cancel_at_terminal_probe() -> None:
        nonlocal probes
        probes += 1
        if probes == 2:
            raise _Cancelled

    rows = source(
        pa.table({"gameid": pa.array([], type=pa.int64())}),
        {},
        probe=cancel_at_terminal_probe,
    )

    with pytest.raises(_Cancelled):
        load(
            rows,
            scratch=scratch,
            mapping=mapping,
            project=project,
            identity_columns=["gameid"],
        )

    assert probes == 2
    assert len(opened) == 1
    assert opened[0].fetch_count == 1
    assert opened[0].closed


def test_target_invalid_page_probes_before_consuming_next_page(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    probes = 0
    consumed = 0

    def cancel_after_invalid_page() -> None:
        nonlocal probes
        probes += 1
        if probes == 2:
            raise _Cancelled

    def records() -> Iterator[dict[str, Any]]:
        nonlocal consumed
        consumed += 1
        yield {"gameid": "not-an-integer", "row_key": "invalid"}
        consumed += 1
        yield {"gameid": 1, "row_key": "must-not-be-consumed"}

    rows = source(
        pa.table({"gameid": pa.array([1], type=pa.int64())}),
        {},
        probe=cancel_after_invalid_page,
    )
    store = NativeStore(rows, ["gameid"])
    monkeypatch.setattr(native_dimension_load, "_PAGE", 1)
    try:
        with pytest.raises(_Cancelled):
            native_dimension_load.load_dimension(
                store,
                "target_dimension",
                records(),
                typed_columns=["gameid"],
                text_columns=["row_key"],
                source_rows=rows,
                runtime_prefix="runtime.relationship_target_dimension",
            )
    finally:
        store.close()

    assert probes == 2
    assert consumed == 1
