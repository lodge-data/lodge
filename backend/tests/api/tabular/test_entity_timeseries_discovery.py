"""Listing an entity's timelines: without it the profile cannot discover them.

Time-series values resolve from the source table at query time, so they are
absent from the entity's property bag. Reading one requires knowing its name
in advance, which meant the entity profile had no way to show that Richard
Penlow's `position` is a timeline at all.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    EntityTimeSeriesPropertyRef,
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def _seed(session: Session, project: Project, *, properties: list[str], sources: int = 1):
    table = DataTable(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Roster",
        pg_table_name=f"dt_{uuid.uuid4().hex[:8]}",
        columns=[
            {"name": "season", "type": "BIGINT"},
            {"name": "position", "type": "TEXT"},
        ],
    )
    entity = Entity(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Rickard Penlow",
        properties={},
    )
    mapping = TabularOntologyMapping(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        version=1,
        status="active",
        name="roster",
        schema_fingerprint="fixture",
        mapping_config={"entity_type": "person"},
    )
    session.add_all([table, entity, mapping])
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
    for name in properties:
        for source in range(sources):
            session.add(
                EntityTimeSeriesPropertyRef(
                    id=uuid.uuid4(),
                    tenant_id=project.tenant_id,
                    project_id=project.id,
                    entity_id=entity.id,
                    mapping_id=mapping.id,
                    materialization_run_id=run.id,
                    datatable_id=table.id,
                    property_name=name,
                    timestamp_column="season",
                    value_column="position",
                    value_type="string",
                    identity_filter={"source_unique_id": f"DI{source}"},
                    identity_filter_key=f"source_unique_id=DI{source}",
                )
            )
    session.commit()
    return entity


def test_lists_every_timeline_property(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    entity = _seed(db_session, project, properties=["position", "conference"])

    response = admin_client.get(f"/api/ontology/entities/{entity.id}/timeseries")

    assert response.status_code == 200, response.text
    names = [item["property_name"] for item in response.json()]
    assert names == ["conference", "position"], "sorted for a stable UI"


def test_merged_entity_collapses_to_one_row_with_a_source_count(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    """A merged person carries one ref per contributing source; the profile
    should show ONE timeline that spans them, not duplicate rows."""
    entity = _seed(db_session, project, properties=["position"], sources=3)

    response = admin_client.get(f"/api/ontology/entities/{entity.id}/timeseries")

    assert response.status_code == 200, response.text
    body = response.json()
    assert len(body) == 1
    assert body[0]["property_name"] == "position"
    assert body[0]["source_count"] == 3


def test_entity_without_timelines_returns_empty(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    entity = _seed(db_session, project, properties=[])

    response = admin_client.get(f"/api/ontology/entities/{entity.id}/timeseries")

    assert response.status_code == 200
    assert response.json() == []


def test_unknown_entity_is_404(admin_client: TestClient) -> None:
    response = admin_client.get(f"/api/ontology/entities/{uuid.uuid4()}/timeseries")
    assert response.status_code == 404


def test_returns_404_for_entity_in_inaccessible_project(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Listing must apply the same project gate as the read path.

    Property names are themselves disclosure -- they reveal what another
    tenant tracks about an entity -- so a caller who cannot reach the
    project gets the same generic 404 the read endpoint gives, with no
    existence oracle.
    """
    import backend.api.ontology.entity_timeseries as endpoint_mod

    entity = _seed(db_session, project, properties=["position"])

    def deny(*args, **kwargs):
        raise HTTPException(status_code=404, detail="Entity not found.")

    monkeypatch.setattr(endpoint_mod, "verify_project_access", deny)

    response = admin_client.get(f"/api/ontology/entities/{entity.id}/timeseries")

    assert response.status_code == 404
    assert response.json()["detail"] == "Entity not found."


def test_requires_authentication(client: TestClient, db_session: Session, project: Project) -> None:
    entity = _seed(db_session, project, properties=["position"])

    response = client.get(f"/api/ontology/entities/{entity.id}/timeseries")

    assert response.status_code in (401, 403)
