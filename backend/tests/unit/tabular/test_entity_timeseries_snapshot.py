from __future__ import annotations

import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import backend.modules.ontology.timeseries.snapshot as snapshot_mod
from backend.core.tables.duckdb import QueryResult


def test_snapshot_returns_latest_value_at_or_before_as_of(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entity_id = uuid.uuid4()
    project_id = uuid.uuid4()
    datatable_id = uuid.uuid4()
    entity = SimpleNamespace(id=entity_id, project_id=project_id)
    table = SimpleNamespace(
        id=datatable_id,
        project_id=project_id,
        archived_at=None,
        columns=[
            {"name": "season", "type": "TEXT"},
            {"name": "role", "type": "TEXT"},
        ],
    )
    refs = [
        SimpleNamespace(
            id=uuid.uuid4(),
            entity_id=entity_id,
            project_id=project_id,
            datatable_id=datatable_id,
            property_name="role_history",
            timestamp_column="season",
            value_column="role",
            value_type="string",
            identity_filter={"person_name": name},
        )
        for name in ("Ada", "Ada Lovelace")
    ]
    session = Mock()
    session.get.return_value = table
    monkeypatch.setattr(
        snapshot_mod,
        "list_entity_timeseries_refs",
        lambda *_args, **_kwargs: {entity_id: refs},
    )
    # These exercise the source-scan path; declare an empty cache so the
    # reader falls through to it rather than querying a fake session.
    monkeypatch.setattr(snapshot_mod, "load_cached_series", lambda *_a, **_k: {})
    monkeypatch.setattr(snapshot_mod, "load_cached_snapshots", lambda *_a, **_k: {})
    monkeypatch.setattr(snapshot_mod, "list_direct_observations", lambda *_a, **_k: [])
    captured_sql: list[str] = []

    def fake_query(
        _session,
        _datatable,
        sql,
        *,
        params=None,
        transaction_id=None,
        source_columns=None,
    ):
        captured_sql.append(sql)
        # One scan covers every identity; each row carries the identity it
        # belongs to in key_0, which is how the reader maps rows back to refs.
        return QueryResult(
            rows=[
                {
                    "key_0": "Ada",
                    "ts": datetime(2023, 7, 1, tzinfo=timezone.utc),
                    "value_0": "athlete",
                    "first_ts": datetime(2020, 7, 1),
                    "last_ts": datetime(2023, 7, 1, tzinfo=timezone.utc),
                },
                {
                    "key_0": "Ada Lovelace",
                    "ts": datetime(2024, 7, 1, tzinfo=timezone.utc),
                    "value_0": "coach",
                    "first_ts": datetime(2021, 7, 1, tzinfo=timezone.utc),
                    "last_ts": datetime(2025, 7, 1, tzinfo=timezone.utc),
                },
            ],
            columns=["key_0", "ts", "value_0", "first_ts", "last_ts"],
        )

    monkeypatch.setattr(snapshot_mod, "query_datatable", fake_query)
    result = snapshot_mod.read_entity_timeseries_snapshot(
        session,
        entity=entity,
        tenant_id=uuid.uuid4(),
        as_of=datetime(2025, 7, 1, tzinfo=timezone.utc),
    )

    assert len(result.values) == 1
    assert result.values[0].property_name == "role_history"
    assert result.values[0].value == "coach"
    assert result.values[0].observed_at == datetime(2024, 7, 1, tzinfo=timezone.utc)
    assert result.values[0].first_observed_at == datetime(2020, 7, 1)
    assert result.values[0].last_observed_at == datetime(2025, 7, 1, tzinfo=timezone.utc)
    assert result.values[0].source_count == 2
    # Both identities are answered by a single partitioned scan rather than
    # one query per identity.
    assert len(captured_sql) == 1
    assert "<= ?" in captured_sql[0]
    assert "row_number() OVER (PARTITION BY key_0 ORDER BY ts DESC)" in captured_sql[0]


def test_snapshot_batches_properties_with_one_source_context(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entity_id = uuid.uuid4()
    project_id = uuid.uuid4()
    datatable_id = uuid.uuid4()
    entity = SimpleNamespace(id=entity_id, project_id=project_id)
    table = SimpleNamespace(
        id=datatable_id,
        project_id=project_id,
        archived_at=None,
        columns=[
            {"name": "season", "type": "TEXT"},
            {"name": "role", "type": "TEXT"},
            {"name": "class_year", "type": "TEXT"},
        ],
    )
    refs = [
        SimpleNamespace(
            id=uuid.UUID(int=1),
            entity_id=entity_id,
            project_id=project_id,
            datatable_id=datatable_id,
            property_name="role_history",
            timestamp_column="season",
            value_column="role",
            value_type="string",
            identity_filter={"person_name": "Ada"},
        ),
        SimpleNamespace(
            id=uuid.UUID(int=2),
            entity_id=entity_id,
            project_id=project_id,
            datatable_id=datatable_id,
            property_name="class_year_history",
            timestamp_column="season",
            value_column="class_year",
            value_type="string",
            identity_filter={"person_name": "Ada"},
        ),
    ]
    session = Mock()
    session.get.return_value = table
    monkeypatch.setattr(
        snapshot_mod,
        "list_entity_timeseries_refs",
        lambda *_args, **_kwargs: {entity_id: refs},
    )
    # These exercise the source-scan path; declare an empty cache so the
    # reader falls through to it rather than querying a fake session.
    monkeypatch.setattr(snapshot_mod, "load_cached_series", lambda *_a, **_k: {})
    monkeypatch.setattr(snapshot_mod, "load_cached_snapshots", lambda *_a, **_k: {})
    monkeypatch.setattr(snapshot_mod, "list_direct_observations", lambda *_a, **_k: [])
    captured_queries: list[tuple[str, list[object]]] = []

    def fake_query(
        _session,
        _datatable,
        sql,
        *,
        params=None,
        transaction_id=None,
        source_columns=None,
    ):
        captured_queries.append((sql, params))
        return QueryResult(
            rows=[
                {
                    "key_0": "Ada",
                    "ts": datetime(2024, 7, 1, tzinfo=timezone.utc),
                    "value_0": "athlete",
                    "value_1": "Sr.",
                    "first_ts": datetime(2021, 7, 1, tzinfo=timezone.utc),
                    "last_ts": datetime(2024, 7, 1, tzinfo=timezone.utc),
                }
            ],
            columns=[
                "key_0",
                "ts",
                "value_0",
                "value_1",
                "first_ts",
                "last_ts",
            ],
        )

    monkeypatch.setattr(snapshot_mod, "query_datatable", fake_query)
    as_of = datetime(2024, 7, 1, tzinfo=timezone.utc)
    result = snapshot_mod.read_entity_timeseries_snapshot(
        session,
        entity=entity,
        tenant_id=uuid.uuid4(),
        as_of=as_of,
    )

    assert len(captured_queries) == 1
    sql, params = captured_queries[0]
    assert "dt.role AS value_0" in sql
    assert "dt.class_year AS value_1" in sql
    # as_of is bound as naive UTC so DuckDB compares it against the column's
    # naive timestamp directly, rather than reconciling the two through the
    # server's session timezone. See test_timeseries_timezone_binding.
    assert params == ["Ada", as_of.replace(tzinfo=None)]
    values = {value.property_name: value.value for value in result.values}
    assert values == {
        "class_year_history": "Sr.",
        "role_history": "athlete",
    }


def test_snapshot_includes_property_without_prior_observation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entity_id = uuid.uuid4()
    project_id = uuid.uuid4()
    ref = SimpleNamespace(
        id=uuid.uuid4(),
        entity_id=entity_id,
        project_id=project_id,
        datatable_id=uuid.uuid4(),
        property_name="class_year_history",
        timestamp_column="season",
        value_column="class_year",
        value_type="string",
        identity_filter={"person_name": "Ada"},
    )
    entity = SimpleNamespace(id=entity_id, project_id=project_id)
    session = Mock()
    session.get.return_value = SimpleNamespace(
        project_id=project_id,
        archived_at=None,
        columns=[
            {"name": "season", "type": "TEXT"},
            {"name": "class_year", "type": "TEXT"},
        ],
    )
    monkeypatch.setattr(
        snapshot_mod,
        "list_entity_timeseries_refs",
        lambda *_args, **_kwargs: {entity_id: [ref]},
    )
    # These exercise the source-scan path; declare an empty cache so the
    # reader falls through to it rather than querying a fake session.
    monkeypatch.setattr(snapshot_mod, "load_cached_series", lambda *_a, **_k: {})
    monkeypatch.setattr(snapshot_mod, "load_cached_snapshots", lambda *_a, **_k: {})
    monkeypatch.setattr(snapshot_mod, "list_direct_observations", lambda *_a, **_k: [])
    monkeypatch.setattr(
        snapshot_mod,
        "query_datatable",
        lambda *_args, **_kwargs: QueryResult(
            rows=[
                {
                    "key_0": "Ada",
                    "ts": None,
                    "value_0": None,
                    "first_ts": datetime(2015, 7, 1, tzinfo=timezone.utc),
                    "last_ts": datetime(2018, 7, 1, tzinfo=timezone.utc),
                }
            ],
            columns=["key_0", "ts", "value_0", "first_ts", "last_ts"],
        ),
    )

    result = snapshot_mod.read_entity_timeseries_snapshot(
        session,
        entity=entity,
        tenant_id=None,
        as_of=datetime(2010, 7, 1, tzinfo=timezone.utc),
    )

    assert result.values[0].value is None
    assert result.values[0].observed_at is None
    assert result.values[0].first_observed_at == datetime(2015, 7, 1, tzinfo=timezone.utc)


def test_snapshot_honors_direct_observation_validity_interval(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entity_id = uuid.uuid4()
    project_id = uuid.uuid4()
    entity = SimpleNamespace(id=entity_id, project_id=project_id)
    observation = SimpleNamespace(
        id=uuid.uuid4(),
        entity_id=entity_id,
        project_id=project_id,
        property_name="location",
        observed_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
        valid_from=datetime(2024, 1, 1, tzinfo=timezone.utc),
        valid_to=datetime(2024, 12, 31, tzinfo=timezone.utc),
        value="Austin",
        value_type="string",
    )
    monkeypatch.setattr(
        snapshot_mod,
        "list_entity_timeseries_refs",
        lambda *_args, **_kwargs: {},
    )
    monkeypatch.setattr(
        snapshot_mod,
        "list_direct_observations",
        lambda *_args, **_kwargs: [observation],
    )

    active = snapshot_mod.read_entity_timeseries_snapshot(
        Mock(),
        entity=entity,
        tenant_id=None,
        as_of=datetime(2024, 6, 1, tzinfo=timezone.utc),
    )
    assert active.values[0].value == "Austin"
    assert active.values[0].observed_at == observation.valid_from
    assert active.values[0].has_open_ended_interval is False

    expired = snapshot_mod.read_entity_timeseries_snapshot(
        Mock(),
        entity=entity,
        tenant_id=None,
        as_of=datetime(2025, 1, 1, tzinfo=timezone.utc),
    )
    assert expired.values[0].value is None


def test_snapshot_marks_open_ended_validity_interval_as_continuing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entity_id = uuid.uuid4()
    project_id = uuid.uuid4()
    entity = SimpleNamespace(id=entity_id, project_id=project_id)
    observation = SimpleNamespace(
        id=uuid.uuid4(),
        entity_id=entity_id,
        project_id=project_id,
        property_name="occupation",
        observed_at=datetime(2026, 9, 1, tzinfo=timezone.utc),
        valid_from=datetime(2025, 1, 1, tzinfo=timezone.utc),
        valid_to=None,
        value="Head Coach",
        value_type="string",
    )
    monkeypatch.setattr(
        snapshot_mod,
        "list_entity_timeseries_refs",
        lambda *_args, **_kwargs: {},
    )
    monkeypatch.setattr(
        snapshot_mod,
        "list_direct_observations",
        lambda *_args, **_kwargs: [observation],
    )

    result = snapshot_mod.read_entity_timeseries_snapshot(
        Mock(),
        entity=entity,
        tenant_id=None,
        as_of=datetime(2026, 9, 1, tzinfo=timezone.utc),
    )

    assert result.values[0].value == "Head Coach"
    assert result.values[0].has_open_ended_interval is True

    before_interval = snapshot_mod.read_entity_timeseries_snapshot(
        Mock(),
        entity=entity,
        tenant_id=None,
        as_of=datetime(2024, 1, 1, tzinfo=timezone.utc),
    )
    assert before_interval.values[0].value is None
    assert before_interval.values[0].has_open_ended_interval is True
