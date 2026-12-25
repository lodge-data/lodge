from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

import backend.api.network.entity_timeseries as endpoint_mod
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.modules.ontology.timeseries import (
    EntityTimeSeriesSnapshot,
    TimeSeriesSnapshotValue,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def test_network_snapshot_returns_all_temporal_values(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Ada",
        properties={},
    )
    db_session.add(entity)
    db_session.commit()
    as_of = datetime(2024, 7, 1, tzinfo=timezone.utc)
    monkeypatch.setattr(
        endpoint_mod,
        "read_entity_timeseries_snapshot",
        lambda *_args, **_kwargs: EntityTimeSeriesSnapshot(
            entity_id=entity.id,
            as_of=as_of,
            values=[
                TimeSeriesSnapshotValue(
                    property_name="role_history",
                    value_type="string",
                    value="athlete",
                    observed_at=as_of,
                    first_observed_at=datetime(2020, 7, 1, tzinfo=timezone.utc),
                    last_observed_at=as_of,
                    has_open_ended_interval=False,
                    source_count=1,
                ),
                TimeSeriesSnapshotValue(
                    property_name="height_history",
                    value_type="string",
                    value="5' 8''",
                    observed_at=as_of,
                    first_observed_at=datetime(2021, 7, 1, tzinfo=timezone.utc),
                    last_observed_at=as_of,
                    has_open_ended_interval=False,
                    source_count=1,
                ),
            ],
        ),
    )

    response = admin_client.get(
        f"/api/network/entity/{entity.id}/timeseries-snapshot",
        params={"project_id": str(project.id), "as_of": as_of.isoformat()},
    )

    assert response.status_code == 200, response.text
    assert response.json()["values"] == [
        {
            "property_name": "role_history",
            "value_type": "string",
            "value": "athlete",
            "observed_at": "2024-07-01T00:00:00Z",
            "first_observed_at": "2020-07-01T00:00:00Z",
            "last_observed_at": "2024-07-01T00:00:00Z",
            "has_open_ended_interval": False,
            "source_count": 1,
        },
        {
            "property_name": "height_history",
            "value_type": "string",
            "value": "5' 8''",
            "observed_at": "2024-07-01T00:00:00Z",
            "first_observed_at": "2021-07-01T00:00:00Z",
            "last_observed_at": "2024-07-01T00:00:00Z",
            "has_open_ended_interval": False,
            "source_count": 1,
        },
    ]


def test_network_snapshot_rejects_cross_project_entity(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Ada",
        properties={},
    )
    db_session.add(entity)
    db_session.commit()

    response = admin_client.get(
        f"/api/network/entity/{entity.id}/timeseries-snapshot",
        params={
            "project_id": str(uuid.uuid4()),
            "as_of": "2024-07-01T00:00:00Z",
        },
    )

    assert response.status_code == 404
