"""Geographic worker publication leaves the next world-map read prepared."""

import uuid

import pytest
from sqlmodel import col, update

from backend.core.network.projections import geo_prewarm
from backend.core.network.projections.binary import constants
from backend.core.network.projections.binary.window_filters import GeoWindowFilters
from backend.models.base import utcnow
from backend.models.knowledge.entity_geo_positions import EntityGeoPosition
from backend.models.workspaces.network_graph_artifact_requests import NetworkGraphArtifactRequest
from backend.models.workspaces.network_graph_projections import NetworkGraphProjection
from backend.tests.api.network.test_geo_window_artifact_build import WORLD_QUERY
from backend.tests.support.geo_seed_helpers import force_worker_window_builds
from backend.tests.unit.network.test_network_graph_binary_geo_elevation import _decode
from backend.tests.unit.network.test_network_graph_binary_geo_window import (
    _seed_two_city_graph,
)
from backend.workers import geo_elevation as worker

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("interrupted", [False, True])
def test_coordinate_refresh_prepares_default_and_requested_world_before_next_read(
    admin_client, db_session, project, session_factory, monkeypatch, interrupted
):
    projection, south, _north = _seed_two_city_graph(db_session, project)
    db_session.execute(
        update(NetworkGraphProjection)
        .where(col(NetworkGraphProjection.id) == projection.id)
        .values(metadata_json={})
    )
    db_session.commit()
    db_session.refresh(projection)
    constants._WINDOW_PAYLOAD_MEMORY_CACHE.clear()
    request = NetworkGraphArtifactRequest(
        project_id=project.id,
        tenant_id=project.tenant_id,
        projection_id=projection.id,
        projection_signature=projection.graph_signature,
        dedupe_key=str(uuid.uuid4()),
        scope_key="__default__",
        variant="window",
        space=geo_prewarm.SPACE_LNGLAT,
        include_labels=True,
        max_nodes=geo_prewarm.GEO_WORLD_WINDOW_MAX_NODES,
        max_edges=1,
        bbox_json=list(geo_prewarm.GEO_WORLD_BBOX),
        filters_json={"entity_types": ["facility"], "center_entity_ids": []},
    )
    db_session.add(request)
    db_session.execute(
        update(EntityGeoPosition)
        .where(col(EntityGeoPosition.entity_id) == south.id)
        .values(lon=-87.0, ground_elevation_m=300.0, updated_at=utcnow())
    )
    db_session.commit()
    projection_id = projection.id
    old_signature = projection.geo_placement_signature
    monkeypatch.setattr(worker.runtime, "get_session", session_factory)
    build = geo_prewarm.ensure_network_graph_binary_window_artifact
    published = []

    def verify_committed_placement(session, **kwargs):
        # An independent reader must see the new placement before storage I/O.
        with session_factory() as reader:
            current = reader.get(NetworkGraphProjection, projection_id)
            assert current.geo_placement_signature != old_signature
            assert current.geo_placement_signature == kwargs["projection"].geo_placement_signature
        published.append(kwargs["filters"])
        return build(session, **kwargs)

    monkeypatch.setattr(
        geo_prewarm, "ensure_network_graph_binary_window_artifact", verify_committed_placement
    )
    if interrupted:

        def fail_before_artifacts(*args, **kwargs):
            raise OSError("object storage unavailable")

        with monkeypatch.context() as patch:
            patch.setattr(worker, "prewarm_network_graph_geo_world_artifact", fail_before_artifacts)
            with pytest.raises(OSError, match="object storage unavailable"):
                worker._refresh_placement(project.id)
        # Placement already committed. The next invocation must still repair
        # missing artifacts when the placement pass has nothing left to do.
        with session_factory() as reader:
            assert (
                reader.get(NetworkGraphProjection, projection_id).geo_placement_signature
                != old_signature
            )

    worker._refresh_placement(project.id)
    assert published == [None, GeoWindowFilters(entity_types=("facility",))]
    constants._WINDOW_PAYLOAD_MEMORY_CACHE.clear()
    db_session.expire_all()
    force_worker_window_builds(monkeypatch)

    def refuse_build(*args, **kwargs):
        raise AssertionError("the geographic worker must have prepared this view")

    monkeypatch.setattr(
        "backend.core.network.projections.binary.cache.build_network_graph_binary_window",
        refuse_build,
    )
    for suffix in ("", "&entity_types=facility"):
        response = admin_client.get(
            f"/api/network/graph/binary?project_id={project.id}{WORLD_QUERY}{suffix}"
        )
        assert response.status_code == 200, response.text
        assert int(response.headers["x-lodge-network-graph-nodes"]) == 2
        _header, arrays = _decode(response.content)
        assert -87.0 in arrays["node_x"]
        assert 300.0 in arrays["node_z"]
