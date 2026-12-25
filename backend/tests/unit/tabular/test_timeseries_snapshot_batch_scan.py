"""A batch snapshot scans each DataTable once, keyed by identity."""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime
from types import SimpleNamespace

from backend.modules.ontology.timeseries import snapshot as snapshot_module


def _ref(*, entity_id, datatable_id, property_name, value_column, identity):
    return SimpleNamespace(
        id=uuid.uuid4(),
        entity_id=entity_id,
        project_id=uuid.UUID(int=1),
        datatable_id=datatable_id,
        timestamp_column="gamedate",
        value_column=value_column,
        value_type="number",
        identity_filter={"player_id": identity},
    )


def test_one_scan_serves_many_entities_and_maps_rows_back(monkeypatch) -> None:
    datatable_id = uuid.uuid4()
    ada, bea = uuid.uuid4(), uuid.uuid4()
    refs = [
        _ref(
            entity_id=ada,
            datatable_id=datatable_id,
            property_name="pts",
            value_column="ptsscored",
            identity="P1",
        ),
        _ref(
            entity_id=ada,
            datatable_id=datatable_id,
            property_name="mins",
            value_column="mins",
            identity="P1",
        ),
        _ref(
            entity_id=bea,
            datatable_id=datatable_id,
            property_name="pts",
            value_column="ptsscored",
            identity="P2",
        ),
    ]
    calls: list[tuple[str, list]] = []
    projected: list[list[str] | None] = []

    def fake_query(session, datatable, sql, *, params, source_columns=None):
        calls.append((sql, params))
        projected.append(source_columns)
        aliases = dict(re.findall(r"dt\.(ptsscored|mins) AS (value_\d+)", sql))
        assert set(aliases) == {"ptsscored", "mins"}
        rows = [
            {
                "key_0": "P1",
                "first_ts": "2025-11-01",
                "last_ts": "2025-11-09",
                "ts": "2025-11-05",
                aliases["ptsscored"]: 12,
                aliases["mins"]: 31,
            },
            {
                "key_0": "P2",
                "first_ts": "2025-11-02",
                "last_ts": "2025-11-02",
                "ts": None,
                "value_0": None,
                "value_1": None,
            },
        ]
        return SimpleNamespace(rows=rows)

    # This exercises the source-scan grouping; declare an empty cache so the
    # reader falls through to it rather than querying a fake session.
    monkeypatch.setattr(snapshot_module, "load_cached_series", lambda *_a, **_k: {})
    monkeypatch.setattr(snapshot_module, "load_cached_snapshots", lambda *_a, **_k: {})
    monkeypatch.setattr(snapshot_module, "query_datatable", fake_query)
    monkeypatch.setattr(
        snapshot_module, "timestamp_expression", lambda datatable, column: f"dt.{column}"
    )
    monkeypatch.setattr(snapshot_module, "naive_utc_bound", lambda value: value)
    session = SimpleNamespace(
        get=lambda model, key: SimpleNamespace(
            id=key, archived_at=None, project_id=uuid.UUID(int=1)
        )
    )

    snapshots = snapshot_module._read_ref_groups(
        session, refs=refs, as_of=datetime(2025, 11, 6, tzinfo=UTC)
    )

    assert len(calls) == 1
    sql, params = calls[0]
    assert "row_number() OVER (PARTITION BY key_0 ORDER BY ts DESC)" in sql
    assert "(dt.player_id = ?) OR (dt.player_id = ?)" in sql
    assert params[:2] == ["P1", "P2"]
    assert snapshots[refs[0].id].value == 12
    assert snapshots[refs[1].id].value == 31
    assert snapshots[refs[0].id].observed_at == "2025-11-05"
    assert snapshots[refs[0].id].last_observed_at == "2025-11-09"
    # Bea has rows in the table but none at or before as_of: bounds, no value.
    assert snapshots[refs[2].id].value is None
    assert snapshots[refs[2].id].first_observed_at == "2025-11-02"
    # The scan must be projected to the columns the SQL names. Reading a wide
    # source table unprojected decodes every column of every active file --
    # 134 of them on the box-score table -- to answer about three.
    # Compare as a set: the value columns are ordered by the refs' random ids,
    # so asserting a sequence here made this test flaky. What matters is which
    # columns the scan reads, not the order they are named in.
    assert len(projected) == 1
    assert set(projected[0]) == {"gamedate", "player_id", "ptsscored", "mins"}


def test_batch_snapshot_scopes_normalized_catalog_by_project(monkeypatch) -> None:
    tenant_id = uuid.uuid4()
    project_a, project_b = uuid.uuid4(), uuid.uuid4()
    entities = [
        SimpleNamespace(id=uuid.uuid4(), project_id=project_a),
        SimpleNamespace(id=uuid.uuid4(), project_id=project_b),
        SimpleNamespace(id=uuid.uuid4(), project_id=project_a),
    ]
    properties = frozenset({"pts"})
    calls = []

    def scoped_catalog(session, *, entity_ids, project_id, tenant_id, property_names):
        calls.append((entity_ids, project_id, tenant_id, property_names))
        return {}

    monkeypatch.setattr(snapshot_module, "list_entity_timeseries_refs", scoped_catalog)
    # These exercise the source-scan path; declare an empty cache so the
    # reader falls through to it rather than querying a fake session.
    monkeypatch.setattr(snapshot_module, "load_cached_series", lambda *_a, **_k: {})
    monkeypatch.setattr(snapshot_module, "load_cached_snapshots", lambda *_a, **_k: {})
    monkeypatch.setattr(snapshot_module, "list_direct_observations", lambda *a, **kw: [])
    snapshots = snapshot_module.read_entities_timeseries_snapshot(
        SimpleNamespace(),
        entities=entities,
        tenant_id=tenant_id,
        as_of=datetime(2025, 11, 6, tzinfo=UTC),
        property_names=properties,
    )

    assert calls == [
        ([entities[0].id, entities[2].id], project_a, tenant_id, properties),
        ([entities[1].id], project_b, tenant_id, properties),
    ]
    assert [snapshot.entity_id for snapshot in snapshots] == [entity.id for entity in entities]
    assert all(snapshot.values == [] for snapshot in snapshots)
