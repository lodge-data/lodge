"""A map read of a projection built before build watermarks existed queues
the build that replaces it, so projections already missing entities heal on
their first view instead of waiting for an unrelated write."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.core.network.projections import materialize_network_graph_projection
from backend.core.network.projections.binary.cache_metadata import (
    update_projection_binary_metadata,
)
from backend.core.network.projections.inputs_watermark import INPUTS_AS_OF_KEY
from backend.core.network.projections.store import load_network_graph_projection
from backend.models.assets.graph_executions import AssetGraphExecution
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.tests.support.geo_seed_helpers import force_worker_window_builds

GEO_WINDOW = "&space=lnglat&max_nodes=10&min_x=-10&min_y=-10&max_x=10&max_y=10"
HEAL_SOURCE = "network_geographic_binary_unwatermarked"


def _built_projection(db_session: Session, project: Project):
    db_session.add(
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="person",
            canonical_name="Grace",
        )
    )
    db_session.commit()
    materialize_network_graph_projection(
        db_session, project_id=project.id, tenant_id=project.tenant_id
    )
    db_session.commit()
    return load_network_graph_projection(
        db_session, project_id=project.id, tenant_id=project.tenant_id
    )


def _heal_sources(db_session: Session, project: Project) -> list[str]:
    db_session.expire_all()
    return [
        source
        for source in db_session.scalars(
            select(AssetGraphExecution.source).where(
                AssetGraphExecution.partition_key == str(project.id)
            )
        )
        if source == HEAL_SOURCE
    ]


@pytest.fixture(autouse=True)
def _no_broker(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("backend.workers.asset_graph.enqueue_asset_graph_drain", lambda **_: None)
    force_worker_window_builds(monkeypatch)


def test_map_read_of_unwatermarked_projection_queues_its_rebuild(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    projection = _built_projection(db_session, project)
    legacy = {k: v for k, v in (projection.metadata_json or {}).items() if k != INPUTS_AS_OF_KEY}
    update_projection_binary_metadata(db_session, projection=projection, metadata=legacy)
    db_session.commit()

    response = admin_client.get(f"/api/network/graph/binary?project_id={project.id}{GEO_WINDOW}")

    assert response.status_code in (200, 202), response.text
    assert _heal_sources(db_session, project) == [HEAL_SOURCE]


def test_map_read_of_watermarked_projection_queues_nothing(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    _built_projection(db_session, project)

    response = admin_client.get(f"/api/network/graph/binary?project_id={project.id}{GEO_WINDOW}")

    assert response.status_code in (200, 202), response.text
    assert _heal_sources(db_session, project) == []
