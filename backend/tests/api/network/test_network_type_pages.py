"""Exact global facets and communities remain available past the first page."""

import pytest

from backend.models.knowledge.entities import Entity
from backend.models.workspaces.network_graph_projections import NetworkGraphProjectionNode
from backend.tests.integration.access.test_viewer_analysis_authority import job as job
from backend.tests.integration.access.test_viewer_analysis_authority import member as member
from backend.tests.support.http_fixtures import _token_for

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def test_stats_pages_preserve_all_257_types_and_communities(
    db_session, project, member, job, client, monkeypatch
):
    _, projection, _ = job
    entities = [
        Entity(
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type=f"Kind {index:03}",
            canonical_name=str(index),
        )
        for index in range(255)
    ]
    db_session.add_all(entities)
    db_session.flush()
    for index, entity in enumerate(entities, 2):
        db_session.add(
            NetworkGraphProjectionNode(
                projection_id=projection.id,
                tenant_id=project.tenant_id,
                entity_id=entity.id,
                x=0,
                y=0,
                community=index,
                lod_rank=index,
            )
        )
    # Give the original two rows distinct types and communities too.
    from sqlalchemy import text

    db_session.execute(
        text("UPDATE entities SET entity_type='Kind 255' WHERE id=:id"), {"id": job[2][0]}
    )
    db_session.execute(
        text("UPDATE entities SET entity_type='Kind 256' WHERE id=:id"), {"id": job[2][1]}
    )
    db_session.execute(
        text(
            "UPDATE network_graph_projection_nodes SET community=lod_rank WHERE projection_id=:id"
        ),
        {"id": projection.id},
    )
    projection.node_count = 257
    projection.edge_count = 0
    projection.community_count = 257
    db_session.add(projection)
    db_session.flush()
    monkeypatch.setattr(
        "backend.api.network.graph._projection_status",
        lambda *args, **kwargs: (projection, "fresh", projection.graph_signature),
    )
    client.headers.update(
        {"Authorization": f"Bearer {_token_for(member)}", "X-Tenant-Id": str(project.tenant_id)}
    )
    names, groups = {}, []
    for offset in (0, 100, 200):
        response = client.get(
            "/api/network/stats",
            params={
                "project_id": str(project.id),
                "type_offset": offset,
                "community_offset": offset,
            },
        )
        assert response.status_code == 200, response.text
        body = response.json()
        names.update(body["type_counts"])
        groups.extend(body["communities"])
        for key in ("type_counts_page", "communities_page"):
            assert body[key]["total"] == 257
            assert body[key]["has_more"] is (offset < 200)
            assert body[key]["next_offset"] == (offset + 100 if offset < 200 else None)
            assert body[key]["complete"] is False
        assert body["node_count"] == 257
    assert len(names) == len(groups) == 257
    assert sum(names.values()) == sum(row["size"] for row in groups) == 257
