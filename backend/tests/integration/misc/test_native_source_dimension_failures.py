"""Failure ownership and late-conversion coverage for source dimensions."""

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
    contribution,
    entity,
    load,
    project_fixture,
    scope,
    scratch_row,
    session_fixture,
    source,
)

pytestmark = pytest.mark.integration


@pytest.fixture
def db_session() -> Iterator[Session]:
    yield from session_fixture()


@pytest.fixture
def project() -> SimpleNamespace:
    return project_fixture()


def _add_row(
    session: Session,
    project: SimpleNamespace,
    *,
    datatable: SimpleNamespace,
    mapping: SimpleNamespace,
    scratch: Any,
    ordinal: int,
    scratch_value: Any,
    persisted_value: Any,
) -> tuple[str, str]:
    endpoint = entity(session, project, f"entity-{ordinal}")
    contribution_id = uuid.uuid4()
    row_key = f"row-{ordinal}"
    contribution(
        session,
        project,
        datatable=datatable,
        mapping=mapping,
        contribution_id=contribution_id,
        identity_values={"gameid": persisted_value},
    )
    scratch_row(
        scratch,
        ordinal=ordinal,
        row_key=row_key,
        entity_id=endpoint.id,
        contribution_id=contribution_id,
        identity_filter={"gameid": scratch_value},
    )
    return row_key, str(endpoint.id)


@pytest.mark.parametrize(
    "bad_value,arrow_type", [(2**70, pa.int64()), (10**400, pa.float64())], ids=["int64", "float64"]
)
def test_late_integer_overflow_closes_cursor_and_restarts_from_scoped_legacy(
    db_session: Session,
    project: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
    bad_value: int,
    arrow_type: Any,
) -> None:
    datatable, mapping, _run, scratch = scope(db_session, project)
    expected = [
        (
            *_add_row(
                db_session,
                project,
                datatable=datatable,
                mapping=mapping,
                scratch=scratch,
                ordinal=ordinal,
                scratch_value=bad_value if ordinal == 2 else ordinal,
                persisted_value=ordinal,
            ),
            ordinal,
        )
        for ordinal in range(3)
    ]
    db_session.commit()
    monkeypatch.setattr(native_source_dimension, "_PAGE", 2)
    monkeypatch.setattr(native_dimension_load, "_PAGE", 2)
    opened: list[Any] = []
    execute = db_session.execute

    def track_execute(statement: Any, *args: Any, **kwargs: Any) -> Any:
        result = execute(statement, *args, **kwargs)
        if statement.get_execution_options().get("stream_results"):
            opened.append(result)
        return result

    monkeypatch.setattr(db_session, "execute", track_execute)
    timings: dict[str, float] = {}
    rows = source(pa.table({"gameid": pa.array([0, 1, 2], type=arrow_type)}), timings)

    count, actual = load(
        rows,
        scratch=scratch,
        mapping=mapping,
        project=project,
        identity_columns=["gameid"],
    )

    assert count == 3
    assert sorted(actual) == sorted(
        (ordinal, row_key, endpoint) for row_key, endpoint, ordinal in expected
    )
    assert len(opened) == 2
    assert all(result.closed for result in opened)
    assert "runtime.relationship_source_dimension_legacy_fallback" in timings
    assert "runtime.relationship_source_dimension_scratch_fastpath" not in timings


@pytest.mark.parametrize(
    "bad_value,arrow_type", [(2**70, pa.int64()), (10**400, pa.float64())], ids=["int64", "float64"]
)
def test_overflow_in_legacy_payload_fails_closed_as_runtime_error(
    db_session: Session, project: SimpleNamespace, bad_value: int, arrow_type: Any
) -> None:
    datatable, mapping, _run, scratch = scope(db_session, project)
    _add_row(
        db_session,
        project,
        datatable=datatable,
        mapping=mapping,
        scratch=scratch,
        ordinal=0,
        scratch_value=bad_value,
        persisted_value=bad_value,
    )
    db_session.commit()
    rows = source(pa.table({"gameid": pa.array([0], type=arrow_type)}), {})

    with pytest.raises(RuntimeError, match="incompatible typed value"):
        load(
            rows,
            scratch=scratch,
            mapping=mapping,
            project=project,
            identity_columns=["gameid"],
        )


def test_shared_target_loader_keeps_raw_arrow_conversion_failure() -> None:
    rows = source(pa.table({"gameid": pa.array([0], type=pa.int64())}), {})
    store = NativeStore(rows, ["gameid"])
    try:
        with pytest.raises(OverflowError):
            native_dimension_load.load_dimension(
                store,
                "target_dimension",
                [{"gameid": 2**70, "row_key": "row"}],
                typed_columns=["gameid"],
                text_columns=["row_key"],
                source_rows=rows,
                runtime_prefix="runtime.relationship_target_dimension",
            )
    finally:
        store.close()


def test_schema_failure_closes_server_cursor_before_generator_consumption(
    db_session: Session,
    project: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _datatable, mapping, _run, scratch = scope(db_session, project)
    endpoint = entity(db_session, project, "entity")
    scratch_row(
        scratch,
        ordinal=0,
        row_key="row",
        entity_id=endpoint.id,
        contribution_id=uuid.uuid4(),
        identity_filter={"gameid": 1},
    )
    db_session.commit()
    rows = source(pa.table({"gameid": pa.array([1], type=pa.int64())}), {})
    store = NativeStore(rows, ["gameid"])
    store._types["gameid"] = None
    opened: list[Any] = []
    execute = db_session.execute

    def track_execute(statement: Any, *args: Any, **kwargs: Any) -> Any:
        result = execute(statement, *args, **kwargs)
        if statement.get_execution_options().get("stream_results"):
            opened.append(result)
        return result

    monkeypatch.setattr(db_session, "execute", track_execute)
    try:
        with pytest.raises(ValueError, match="no Arrow source type"):
            native_source_dimension._load_source_entities(
                store,
                scratch=scratch,
                statement=native_source_dimension._scratch_identity_sql(True),
                params=native_source_dimension._scope_params(
                    scratch,
                    mapping,
                    SimpleNamespace(
                        project_id=project.id,
                        tenant_id=project.tenant_id,
                        project_branch_id=None,
                    ),
                ),
                identity_columns=["gameid"],
                source_rows=rows,
                invalid_record_error=RuntimeError,
                query_stage="runtime.relationship_source_dimension_scratch_query_open",
            )
    finally:
        store.close()

    assert len(opened) == 1
    assert opened[0].closed
