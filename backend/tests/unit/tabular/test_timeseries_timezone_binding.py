"""Instant comparisons must not travel through the server's local timezone.

``timestamp_expression`` yields a NAIVE timestamp: a real TIMESTAMP column is
naive, and a TEXT column is TRY_CAST, which drops any UTC offset in the string.
If the other side of ``ts <= as_of`` is bound as a timezone-AWARE datetime,
DuckDB reconciles the two through the session timezone and the comparison
silently shifts by the server's UTC offset.

The symptom was an entity whose newest values were invisible. On a machine in
America/Chicago an observation recorded at 23:23 UTC did not appear until
05:00 UTC the following day, five hours late, and the profile reported
"0 / 3 recorded" while the rows sat in the table the whole time.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

import backend.modules.ontology.timeseries.service as service_mod
import backend.modules.ontology.timeseries.snapshot as snapshot_mod
from backend.core.tables.duckdb import QueryResult
from backend.modules.ontology.timeseries.sql import naive_utc_bound

CHICAGO_EVENING = datetime(2026, 8, 19, 23, 49, 47, tzinfo=timezone.utc)


class TestNaiveUtcBound:
    def test_converts_an_aware_instant_to_naive_utc(self) -> None:
        bound = naive_utc_bound(CHICAGO_EVENING)
        assert bound.tzinfo is None
        assert bound == datetime(2026, 8, 19, 23, 49, 47)

    def test_normalises_a_non_utc_offset_before_dropping_it(self) -> None:
        # The wall-clock digits must be UTC's, not the original zone's.
        chicago = timezone(timedelta(hours=-5))
        bound = naive_utc_bound(datetime(2026, 8, 19, 18, 49, 47, tzinfo=chicago))
        assert bound == datetime(2026, 8, 19, 23, 49, 47)

    def test_leaves_an_already_naive_instant_alone(self) -> None:
        naive = datetime(2026, 8, 19, 23, 49, 47)
        assert naive_utc_bound(naive) is naive


def _entity_and_table() -> tuple[SimpleNamespace, SimpleNamespace, uuid.UUID]:
    entity_id = uuid.uuid4()
    project_id = uuid.uuid4()
    datatable_id = uuid.uuid4()
    entity = SimpleNamespace(id=entity_id, project_id=project_id)
    table = SimpleNamespace(
        id=datatable_id,
        project_id=project_id,
        archived_at=None,
        # TEXT is the case that bites: TRY_CAST drops the offset in the string.
        columns=[
            {"name": "observed_at", "type": "TEXT"},
            {"name": "x", "type": "TEXT"},
        ],
    )
    return entity, table, datatable_id


def test_snapshot_binds_as_of_without_a_timezone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entity, table, datatable_id = _entity_and_table()
    ref = SimpleNamespace(
        id=uuid.uuid4(),
        tenant_id=None,
        entity_id=entity.id,
        project_id=entity.project_id,
        project_branch_id=None,
        datatable_id=datatable_id,
        property_name="x",
        timestamp_column="observed_at",
        value_column="x",
        value_type="number",
        identity_filter={},
    )
    session = MagicMock()
    session.execute.return_value.scalars.return_value = []
    session.exec.return_value.all.return_value = []
    session.get.return_value = table
    session.scalars.return_value.all.return_value = []
    monkeypatch.setattr(
        snapshot_mod,
        "list_entity_timeseries_refs",
        lambda *_args, **_kwargs: {entity.id: [ref]},
    )
    captured: list[list] = []

    def fake_query(
        _session, _datatable, sql, *, params=None, transaction_id=None, source_columns=None
    ):
        captured.append(list(params or []))
        return QueryResult(
            rows=[{"ts": None, "value_0": None, "first_ts": None, "last_ts": None}],
            columns=["ts", "value_0", "first_ts", "last_ts"],
        )

    monkeypatch.setattr(snapshot_mod, "query_datatable", fake_query)
    snapshot_mod.read_entity_timeseries_snapshot(
        session,
        entity=entity,
        tenant_id=None,
        as_of=CHICAGO_EVENING,
    )

    assert captured, "the snapshot never queried the table"
    bound = captured[0][-1]
    assert isinstance(bound, datetime)
    assert bound.tzinfo is None, (
        "as_of was bound with a timezone, so DuckDB will reconcile it against "
        "the naive column through the session timezone and shift the comparison"
    )
    assert bound == datetime(2026, 8, 19, 23, 49, 47)


def test_history_read_binds_its_window_without_a_timezone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entity, table, datatable_id = _entity_and_table()
    ref = SimpleNamespace(
        id=uuid.uuid4(),
        tenant_id=None,
        entity_id=entity.id,
        project_id=entity.project_id,
        project_branch_id=None,
        datatable_id=datatable_id,
        property_name="x",
        timestamp_column="observed_at",
        value_column="x",
        value_type="number",
        identity_filter={},
    )
    session = MagicMock()
    session.execute.return_value.scalars.return_value = []
    session.get.return_value = table
    session.scalars.return_value.all.return_value = []
    captured: list[list] = []

    def fake_query(
        _session, _datatable, sql, *, params=None, transaction_id=None, source_columns=None
    ):
        captured.append(list(params or []))
        assert source_columns == ["observed_at", "x"]
        return QueryResult(rows=[], columns=["ts", "value"])

    monkeypatch.setattr(service_mod, "query_datatable", fake_query)
    service_mod._read_single_ref(
        session,
        ref=ref,
        start=CHICAGO_EVENING - timedelta(hours=1),
        end=CHICAGO_EVENING,
        granularity="raw",
        limit=100,
    )

    assert captured, "the history read never queried the table"
    start_bound, end_bound = captured[0][0], captured[0][1]
    assert start_bound.tzinfo is None and end_bound.tzinfo is None, (
        "a zone-aware window makes the range filter shift by the server's "
        "local offset, hiding recent points"
    )
    assert end_bound == datetime(2026, 8, 19, 23, 49, 47)
