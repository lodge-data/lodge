"""Integration tests for the aggregation-options choice-card endpoint."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

import backend.api.tabular_ontology as endpoint_mod
from backend.core.connectors.security.crypto import encrypt_credentials
from backend.core.tables.duckdb import QueryResult
from backend.models.connectors.configs import ConnectorConfig
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def _make_datatable(
    session: Session,
    project: Project,
    *,
    name: str = "Crypto Observations",
    row_count: int = 4,
    connector_config_id: uuid.UUID | None = None,
) -> DataTable:
    table = DataTable(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name=name,
        pg_table_name=f"dt_{uuid.uuid4().hex[:8]}",
        columns=[
            {"name": "coin_id", "type": "TEXT"},
            {"name": "timestamp", "type": "TEXT"},
            {"name": "price", "type": "NUMERIC"},
        ],
        row_count=row_count,
        connector_config_id=connector_config_id,
    )
    session.add(table)
    session.commit()
    session.refresh(table)
    return table


def _make_coingecko_connector(session: Session, project: Project) -> ConnectorConfig:
    """CoinGecko's Source declares DEFAULT_ENTITY_MODEL='time_series'.
    The predictor finds it via DataTable.connector_config_id (the FK
    populated on connector-fed tables)."""
    connector = ConnectorConfig(
        id=uuid.uuid4(),
        project_id=project.id,
        tenant_id=project.tenant_id,
        connector_type="coingecko",
        display_name="CoinGecko Top 10",
        credentials_encrypted=encrypt_credentials({}),
        status="active",
        config_json={"coin_ids": ["bitcoin"]},
    )
    session.add(connector)
    session.commit()
    session.refresh(connector)
    return connector


def test_returns_four_options_with_predicted_counts(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    table = _make_datatable(db_session, project, row_count=4)

    def fake_query(session, datatable, sql, *, params=None, transaction_id=None):
        # Count(distinct (coin_id)) for the seeded data = 2 coins.
        return QueryResult(rows=[{"n_rows": 4, "n_identity": 2}], columns=["n_rows", "n_identity"])

    monkeypatch.setattr(endpoint_mod, "query_datatable", fake_query)
    response = admin_client.get(
        f"/api/tables/{table.id}/ontology/aggregation-options",
        params={"identity_columns": ["coin_id"]},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["row_count"] == 4
    assert body["distinct_identity_count"] == 2
    aggs = {opt["aggregation"]: opt for opt in body["options"]}
    assert set(aggs) == {
        "row_per_entity",
        "latest_per_identity",
        "aggregate_per_identity",
        "time_series",
    }
    assert aggs["row_per_entity"]["predicted_entity_count"] == 4
    assert aggs["latest_per_identity"]["predicted_entity_count"] == 2
    assert aggs["aggregate_per_identity"]["predicted_entity_count"] == 2
    assert aggs["time_series"]["predicted_entity_count"] == 2
    assert aggs["latest_per_identity"]["required_fields"] == ["latest_recency_column"]
    assert aggs["aggregate_per_identity"]["required_fields"] == []
    assert aggs["time_series"]["required_fields"] == ["time_series_properties"]


def test_recommends_connector_default_when_known(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A CoinGecko-fed table should be recommended `time_series` because
    the CoinGecko Source class declares that as DEFAULT_ENTITY_MODEL."""
    connector = _make_coingecko_connector(db_session, project)
    table = _make_datatable(db_session, project, connector_config_id=connector.id)

    monkeypatch.setattr(
        endpoint_mod,
        "query_datatable",
        lambda *a, **kw: QueryResult(
            rows=[{"n_rows": 4, "n_identity": 1}], columns=["n_rows", "n_identity"]
        ),
    )
    response = admin_client.get(
        f"/api/tables/{table.id}/ontology/aggregation-options",
        params={"identity_columns": ["coin_id"]},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["recommended"] == "time_series"
    assert body["connector_display_name"] == "CoinGecko Top 10"
    assert "coingecko" in body["recommended_reason"].lower()


def test_falls_back_to_row_per_entity_when_no_connector(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An uploaded CSV (no connector ancestry) with row count under
    the ceiling defaults to row_per_entity."""
    table = _make_datatable(db_session, project, row_count=50)

    monkeypatch.setattr(
        endpoint_mod,
        "query_datatable",
        lambda *a, **kw: QueryResult(
            rows=[{"n_rows": 50, "n_identity": 50}], columns=["n_rows", "n_identity"]
        ),
    )
    response = admin_client.get(
        f"/api/tables/{table.id}/ontology/aggregation-options",
        params={"identity_columns": ["coin_id"]},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["recommended"] == "row_per_entity"
    assert body["connector_display_name"] is None


def test_recommends_dedup_when_row_per_entity_blocked(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No connector hint, over the ceiling, AND the table looks like
    history (200k rows over 100 identities, with a ``timestamp`` column) ->
    recommend time_series.

    This fixture IS a true fact table -- crypto price observations -- so
    latest_per_identity would keep one row per coin and silently discard
    the price history. The recommendation now reflects that."""
    table = _make_datatable(db_session, project, row_count=200_000)

    monkeypatch.setattr(
        endpoint_mod,
        "query_datatable",
        lambda *a, **kw: QueryResult(
            rows=[{"n_rows": 200_000, "n_identity": 100}], columns=["n_rows", "n_identity"]
        ),
    )
    response = admin_client.get(
        f"/api/tables/{table.id}/ontology/aggregation-options",
        params={"identity_columns": ["coin_id"]},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["recommended"] == "time_series"
    assert "history" in body["recommended_reason"]
    aggs = {opt["aggregation"]: opt for opt in body["options"]}
    assert aggs["row_per_entity"]["predicted_entity_count"] == 200_000


def test_recommends_aggregate_for_repeated_non_temporal_identities(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    table = _make_datatable(db_session, project, name="Roster", row_count=12)
    table.columns = [
        {"name": "coin_id", "type": "TEXT"},
        {"name": "team_id", "type": "TEXT"},
        {"name": "position", "type": "TEXT"},
    ]
    db_session.add(table)
    db_session.commit()
    monkeypatch.setattr(
        endpoint_mod,
        "query_datatable",
        lambda *a, **kw: QueryResult(
            rows=[{"n_rows": 12, "n_identity": 4}], columns=["n_rows", "n_identity"]
        ),
    )

    response = admin_client.get(
        f"/api/tables/{table.id}/ontology/aggregation-options",
        params={"identity_columns": ["coin_id"]},
    )

    assert response.status_code == 200, response.text
    assert response.json()["recommended"] == "aggregate_per_identity"
    assert "without a trustworthy time column" in response.json()["recommended_reason"]


def test_handles_no_live_transaction_gracefully(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """For freshly created tables with no live snapshot, the dedup
    counts fall back to row_count -- the operator can still pick a
    mode, but the choice card surfaces the uncertainty via
    distinct_identity_count=null."""
    from backend.core.tables.duckdb import NoLiveTransactionError

    table = _make_datatable(db_session, project, row_count=10)

    def fake_query(*a, **kw):
        raise NoLiveTransactionError("no live snapshot")

    monkeypatch.setattr(endpoint_mod, "query_datatable", fake_query)
    response = admin_client.get(
        f"/api/tables/{table.id}/ontology/aggregation-options",
        params={"identity_columns": ["coin_id"]},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["distinct_identity_count"] is None
    aggs = {opt["aggregation"]: opt for opt in body["options"]}
    # Falls back to row count for the dedup modes when DuckDB couldn't
    # produce a true distinct count.
    assert aggs["latest_per_identity"]["predicted_entity_count"] == 10
    assert aggs["aggregate_per_identity"]["predicted_entity_count"] == 10


def test_rejects_unknown_identity_column(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    table = _make_datatable(db_session, project)

    response = admin_client.get(
        f"/api/tables/{table.id}/ontology/aggregation-options",
        params={"identity_columns": ["nonexistent_col"]},
    )

    assert response.status_code == 400
    assert "nonexistent_col" in response.json()["detail"]


def test_requires_admin(client: TestClient, db_session: Session, project: Project) -> None:
    table = _make_datatable(db_session, project)

    response = client.get(
        f"/api/tables/{table.id}/ontology/aggregation-options",
        params={"identity_columns": ["coin_id"]},
    )

    assert response.status_code in (401, 403)


def test_skips_distinct_count_for_oversized_table(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A table over the row-count ceiling must NOT trigger DuckDB --
    the COUNT(DISTINCT) scan would pin a worker for many seconds.
    The choice card handles distinct_identity_count=null gracefully."""
    table = _make_datatable(db_session, project, row_count=20_000_000)
    called = False

    def fake_query(*args, **kwargs):
        nonlocal called
        called = True
        return QueryResult(rows=[{"n": 1}], columns=["n"])

    monkeypatch.setattr(endpoint_mod, "query_datatable", fake_query)
    response = admin_client.get(
        f"/api/tables/{table.id}/ontology/aggregation-options",
        params={"identity_columns": ["coin_id"]},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["distinct_identity_count"] is None
    assert called is False, "DuckDB must not be hit for tables over the ceiling"
