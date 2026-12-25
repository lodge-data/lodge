"""Integration tests for /ontology/entities/{id}/timeseries/{property}."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

import backend.api.ontology.entity_timeseries as endpoint_mod  # noqa: F401 - route import
import backend.modules.ontology.timeseries.service as service_mod
from backend.core.tables.duckdb import QueryResult
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_timeseries_observations import (
    EntityTimeSeriesObservation,
)
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    EntityTimeSeriesPropertyRef,
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def _make_datatable(session: Session, project: Project) -> DataTable:
    table = DataTable(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Crypto Observations",
        pg_table_name=f"dt_{uuid.uuid4().hex[:8]}",
        columns=[
            {"name": "coin_id", "type": "TEXT"},
            {"name": "timestamp", "type": "TIMESTAMP"},
            {"name": "price", "type": "NUMERIC"},
        ],
    )
    session.add(table)
    session.commit()
    session.refresh(table)
    return table


def _make_entity_with_ref(
    session: Session,
    project: Project,
    table: DataTable,
    *,
    identity_value: str = "bitcoin",
    property_name: str = "price",
    value_type: str = "number",
) -> tuple[Entity, EntityTimeSeriesPropertyRef]:
    entity = Entity(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="cryptocurrency",
        canonical_name=identity_value,
        properties={},
    )
    mapping = TabularOntologyMapping(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        version=1,
        status="active",
        name="ts ref fixture mapping",
        schema_fingerprint="fixture",
        mapping_config={
            "entity_type": "cryptocurrency",
            "identity_columns": ["coin_id"],
            "name_column": None,
            "property_mappings": [],
            "relationship_mappings": [],
            "schema_fingerprint": "fixture",
            "aggregation": "time_series",
            "time_series_properties": [
                {
                    "property": property_name,
                    "timestamp_column": "timestamp",
                    "value_column": "price",
                    "value_type": value_type,
                }
            ],
        },
    )
    session.add(mapping)
    session.add(entity)
    session.flush()
    run = TabularOntologyMaterializationRun(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        schema_fingerprint="fixture",
        status="completed",
    )
    session.add(run)
    session.flush()
    ref = EntityTimeSeriesPropertyRef(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_id=entity.id,
        mapping_id=mapping.id,
        materialization_run_id=run.id,
        datatable_id=table.id,
        property_name=property_name,
        timestamp_column="timestamp",
        value_column="price",
        value_type=value_type,
        identity_filter={"coin_id": identity_value},
    )
    session.add(ref)
    session.commit()
    session.refresh(entity)
    session.refresh(ref)
    return entity, ref


def _make_direct_entity(session: Session, project: Project) -> Entity:
    entity = Entity(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Sparse Timeline Person",
        properties={},
    )
    session.add(entity)
    session.commit()
    session.refresh(entity)
    return entity


def test_direct_interval_observation_inserts_replays_and_reads_without_datatable(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    entity = _make_direct_entity(db_session, project)
    path = f"/api/ontology/entities/{entity.id}/timeseries/location/observations"
    payload = {
        "project_id": str(project.id),
        "observations": [
            {
                "observed_at": "2026-08-31T12:00:00Z",
                "valid_from": "2024-01-01T00:00:00Z",
                "valid_to": "2025-06-30T23:59:59Z",
                "value": "Austin, Texas",
                "value_type": "string",
                "evidence": "Opened profile states this residence interval.",
                "idempotency_key": "profile-location-austin-2024",
            }
        ],
    }

    created = admin_client.post(path, json=payload)
    assert created.status_code == 201, created.text
    assert created.json()["inserted"] == 1
    replayed = admin_client.post(path, json=payload)
    assert replayed.status_code == 201, replayed.text
    assert replayed.json()["inserted"] == 0
    assert replayed.json()["replayed"] == 1
    conflicting = {
        **payload,
        "observations": [{**payload["observations"][0], "value": "Dallas, Texas"}],
    }
    conflict = admin_client.post(path, json=conflicting)
    assert conflict.status_code == 422
    assert "different observation" in conflict.text
    missing_start = {
        **payload,
        "observations": [
            {
                **payload["observations"][0],
                "valid_from": None,
            }
        ],
    }
    invalid_interval = admin_client.post(path, json=missing_start)
    assert invalid_interval.status_code == 422
    assert "valid_to requires valid_from" in invalid_interval.text

    rows = list(
        db_session.exec(
            select(EntityTimeSeriesObservation).where(
                EntityTimeSeriesObservation.entity_id == entity.id
            )
        ).all()
    )
    assert len(rows) == 1
    assert rows[0].valid_from is not None
    assert rows[0].valid_to is not None

    read = admin_client.get(
        f"/api/ontology/entities/{entity.id}/timeseries/location",
        params={
            # The query window sits inside the validity interval. A proper
            # interval must be returned even though it started before the window.
            "start": "2025-01-01T00:00:00Z",
            "end": "2025-02-01T00:00:00Z",
        },
    )
    assert read.status_code == 200, read.text
    body = read.json()
    assert body["source_kind"] == "direct"
    assert body["datatable_id"] is None
    assert body["points"] == [
        {
            "timestamp": "2024-01-01T00:00:00Z",
            "value": "Austin, Texas",
            "source_ref_id": None,
            "observed_at": "2026-08-31T12:00:00Z",
            "valid_from": "2024-01-01T00:00:00Z",
            "valid_to": "2025-06-30T23:59:59Z",
            # A raw native point names its row, so one entry can be deleted.
            "observation_id": str(rows[0].id),
        }
    ]


def test_returns_points_within_range(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    table = _make_datatable(db_session, project)
    entity, _ref = _make_entity_with_ref(db_session, project, table)
    captured: dict = {}

    def fake_query(
        session,
        datatable,
        sql,
        *,
        params=None,
        transaction_id=None,
        source_columns=None,
    ):
        captured["sql"] = sql
        captured["params"] = params
        captured["datatable_id"] = datatable.id
        return QueryResult(
            rows=[
                {"ts": datetime(2026, 5, 8, 10, 0, tzinfo=timezone.utc), "value": 65000.0},
                {"ts": datetime(2026, 5, 8, 11, 0, tzinfo=timezone.utc), "value": 65500.0},
            ],
            columns=["ts", "value"],
        )

    monkeypatch.setattr(service_mod, "query_datatable", fake_query)
    response = admin_client.get(
        f"/api/ontology/entities/{entity.id}/timeseries/price",
        params={
            "start": "2026-05-08T00:00:00Z",
            "end": "2026-05-08T23:59:59Z",
        },
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["point_count"] == 2
    assert body["truncated"] is False
    assert body["points"][0]["value"] == 65000.0
    # Identity filter must round-trip into the SQL params so the read
    # is scoped to THIS entity's bucket, not the whole DataTable.
    assert "bitcoin" in captured["params"]
    # The value column gets rendered as a bare identifier in the SELECT.
    assert "dt.price" in captured["sql"]


def test_granularity_buckets_apply_aggregation(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    table = _make_datatable(db_session, project)
    entity, _ref = _make_entity_with_ref(db_session, project, table)
    captured: dict = {}

    def fake_query(
        session,
        datatable,
        sql,
        *,
        params=None,
        transaction_id=None,
        source_columns=None,
    ):
        captured["sql"] = sql
        return QueryResult(
            rows=[{"ts": datetime(2026, 5, 8, 10, 0, tzinfo=timezone.utc), "value": 65250.0}],
            columns=["ts", "value"],
        )

    monkeypatch.setattr(service_mod, "query_datatable", fake_query)
    response = admin_client.get(
        f"/api/ontology/entities/{entity.id}/timeseries/price",
        params={
            "start": "2026-05-08T00:00:00Z",
            "end": "2026-05-08T23:59:59Z",
            "granularity": "hour",
        },
    )

    assert response.status_code == 200, response.text
    assert "time_bucket" in captured["sql"], "hour granularity must use time_bucket"
    assert "INTERVAL 1 HOUR" in captured["sql"]
    # Numeric value_type aggregates with AVG (the test ref has
    # value_type='number').
    assert "AVG" in captured["sql"]


def test_truncation_flag_when_limit_exceeded(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    table = _make_datatable(db_session, project)
    entity, _ref = _make_entity_with_ref(db_session, project, table)

    def fake_query(
        session,
        datatable,
        sql,
        *,
        params=None,
        transaction_id=None,
        source_columns=None,
    ):
        # Return limit+1 rows so the endpoint flags truncation.
        return QueryResult(
            rows=[
                {"ts": datetime(2026, 5, 8, 10, 0, tzinfo=timezone.utc), "value": float(i)}
                for i in range(4)
            ],
            columns=["ts", "value"],
        )

    monkeypatch.setattr(service_mod, "query_datatable", fake_query)
    response = admin_client.get(
        f"/api/ontology/entities/{entity.id}/timeseries/price",
        params={
            "start": "2026-05-08T00:00:00Z",
            "end": "2026-05-08T23:59:59Z",
            "limit": 3,
        },
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["truncated"] is True
    assert body["point_count"] == 3, "must trim to limit"


def test_returns_404_when_no_ref_for_property(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    table = _make_datatable(db_session, project)
    entity, _ref = _make_entity_with_ref(db_session, project, table)

    response = admin_client.get(
        f"/api/ontology/entities/{entity.id}/timeseries/nonexistent_property",
        params={
            "start": "2026-05-08T00:00:00Z",
            "end": "2026-05-08T23:59:59Z",
        },
    )

    assert response.status_code == 404


def test_requires_admin(client: TestClient, db_session: Session, project: Project) -> None:
    table = _make_datatable(db_session, project)
    entity, _ref = _make_entity_with_ref(db_session, project, table)

    response = client.get(
        f"/api/ontology/entities/{entity.id}/timeseries/price",
        params={
            "start": "2026-05-08T00:00:00Z",
            "end": "2026-05-08T23:59:59Z",
        },
    )

    assert response.status_code in (401, 403)


def test_rejects_invalid_time_range(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    table = _make_datatable(db_session, project)
    entity, _ref = _make_entity_with_ref(db_session, project, table)

    response = admin_client.get(
        f"/api/ontology/entities/{entity.id}/timeseries/price",
        params={
            "start": "2026-05-08T23:59:59Z",
            "end": "2026-05-08T00:00:00Z",
        },
    )

    assert response.status_code == 400
    assert "start must be" in response.json()["detail"]


def test_rejects_excessive_time_span(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    """A century-spanning request would force DuckDB to scan every row in
    the WHERE-matched range before LIMIT could truncate; cap at 10y."""
    table = _make_datatable(db_session, project)
    entity, _ref = _make_entity_with_ref(db_session, project, table)

    response = admin_client.get(
        f"/api/ontology/entities/{entity.id}/timeseries/price",
        params={
            "start": "1900-01-01T00:00:00Z",
            "end": "2099-12-31T23:59:59Z",
        },
    )

    assert response.status_code == 400
    assert "span" in response.json()["detail"].lower()


def test_unsafe_ref_column_returns_500_before_query(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """If a corrupted ref ever lands in Postgres with a column name
    containing SQL metacharacters, the safe-identifier guard must
    refuse before composing SQL -- never reach DuckDB with attacker-
    controlled identifiers."""
    table = _make_datatable(db_session, project)
    entity, ref = _make_entity_with_ref(db_session, project, table)
    ref.timestamp_column = "timestamp; DROP TABLE entities; --"
    db_session.add(ref)
    db_session.commit()

    called = False

    def fake_query(*args, **kwargs):
        nonlocal called
        called = True
        return QueryResult(rows=[], columns=[])

    monkeypatch.setattr(service_mod, "query_datatable", fake_query)
    response = admin_client.get(
        f"/api/ontology/entities/{entity.id}/timeseries/price",
        params={
            "start": "2026-05-08T00:00:00Z",
            "end": "2026-05-08T23:59:59Z",
        },
    )

    assert response.status_code == 500
    assert called is False, "must not reach DuckDB with an unsafe identifier"


def test_returns_404_for_entity_in_inaccessible_project(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An entity whose project the caller can't access must return 404
    'Entity not found.' -- never the more-specific 'no time-series
    property X' message that would let a caller probe for entity
    existence in projects they shouldn't see."""
    import backend.api.ontology.entity_timeseries as endpoint_mod_inner

    table = _make_datatable(db_session, project)
    entity, _ref = _make_entity_with_ref(db_session, project, table)

    def deny(*args, **kwargs):
        from fastapi import HTTPException

        raise HTTPException(status_code=404, detail="Entity not found.")

    monkeypatch.setattr(endpoint_mod_inner, "verify_project_access", deny)
    response = admin_client.get(
        f"/api/ontology/entities/{entity.id}/timeseries/price",
        params={
            "start": "2026-05-08T00:00:00Z",
            "end": "2026-05-08T23:59:59Z",
        },
    )

    assert response.status_code == 404
    assert response.json()["detail"] == "Entity not found.", (
        "auth-denied path must not leak that the entity exists"
    )
