"""The HTTP timeline can combine source-table and direct observations."""

from datetime import datetime

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

import backend.modules.ontology.timeseries.service as service
from backend.core.tables.duckdb import QueryResult
from backend.models.projects.projects import Project
from backend.tests.api.tabular.test_ontology_entity_timeseries import (
    _make_datatable,
    _make_entity_with_ref,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def test_mixed_direct_and_table_timestamps_are_ordered(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    table = _make_datatable(db_session, project)
    entity, ref = _make_entity_with_ref(db_session, project, table)
    created = admin_client.post(
        f"/api/ontology/entities/{entity.id}/timeseries/price/observations",
        json={
            "project_id": str(project.id),
            "observations": [{
                "observed_at": "2026-05-10T00:00:00Z",
                "valid_from": "2026-05-08T09:00:00Z",
                "value": 2,
                "value_type": "number",
                "evidence": "Direct price observation",
                "idempotency_key": "mixed-timeline-test",
            }],
        },
    )
    assert created.status_code == 201, created.text

    def query(*args, **kwargs):
        return QueryResult(
            rows=[{"ts": datetime(2026, 5, 8, 10), "value": 3, "source_idx": 0}],
            columns=["ts", "value", "source_idx"],
        )

    monkeypatch.setattr(service, "query_datatable", query)
    response = admin_client.get(
        f"/api/ontology/entities/{entity.id}/timeseries/price",
        params={"start": "2026-05-08T00:00:00Z", "end": "2026-05-09T00:00:00Z"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["source_kind"] == "mixed"
    assert [point["value"] for point in body["points"]] == [2.0, 3.0]
    assert body["points"][1]["source_ref_id"] == str(ref.id)
