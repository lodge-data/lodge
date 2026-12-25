"""The shared asset lineage graph focused on a transform.

The transform editor's Lineage tab renders the same graph as documents,
entities, and tables, with the transform as the origin. These tests pin the
data that graph needs: edges written by a real transform run put the input
tables upstream of the transform and the output table, plus whatever
consumes it, downstream.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.transforms.lineage import emit_transform_lineage
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.lineage import record_edge
from backend.tests.unit.pipelines.transform_lineage_helpers import seed_input, seed_transform

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def _node_refs(body: dict) -> set[tuple[str, str]]:
    return {(node["kind"], node["id"]) for node in body["nodes"]}


def _edge_refs(body: dict) -> set[tuple[str, str, str, str, str]]:
    return {
        (
            edge["upstream_kind"],
            edge["upstream_id"],
            edge["edge_type"],
            edge["downstream_kind"],
            edge["downstream_id"],
        )
        for edge in body["edges"]
    }


def test_transform_origin_graph_shows_inputs_upstream_and_consumers_downstream(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    games = seed_input(db_session, project, suffix="tlg_games", rows=[])
    rosters = seed_input(db_session, project, suffix="tlg_rosters", rows=[])
    scores = seed_input(db_session, project, suffix="tlg_scores", rows=[])
    transform = seed_transform(
        db_session,
        project,
        display_name="Score games",
        kind="sql",
        source_code="SELECT 1 AS id",
        inputs=[
            {"kind": "datatable", "id": str(games.id)},
            {"kind": "datatable", "id": str(rosters.id)},
        ],
    )
    emit_transform_lineage(
        db_session,
        transform,
        output_asset_kind="datatable",
        output_asset_id=scores.id,
        row_count=0,
    )
    team = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="team",
        canonical_name="Badgers",
    )
    db_session.add(team)
    db_session.flush()
    record_edge(
        db_session,
        upstream_kind=AssetKind.DATATABLE,
        upstream_id=scores.id,
        downstream_kind=AssetKind.ENTITY,
        downstream_id=team.id,
        edge_type="produces",
    )
    db_session.commit()

    upstream = admin_client.get(
        f"/api/assets/transform/{transform.id}/lineage",
        params={"direction": "upstream", "depth": 4},
    )
    downstream = admin_client.get(
        f"/api/assets/transform/{transform.id}/lineage",
        params={"direction": "downstream", "depth": 4},
    )

    assert upstream.status_code == 200, upstream.text
    assert downstream.status_code == 200, downstream.text
    up, down = upstream.json(), downstream.json()
    transform_ref = (AssetKind.TRANSFORM.value, str(transform.id))
    table = AssetKind.DATATABLE.value

    assert up["origin"]["kind"] == AssetKind.TRANSFORM.value
    assert up["origin"]["id"] == str(transform.id)
    assert up["origin"]["name"] == "Score games"
    assert _node_refs(up) == {transform_ref, (table, str(games.id)), (table, str(rosters.id))}
    assert _edge_refs(up) == {
        (table, str(games.id), "consumed_by", *transform_ref),
        (table, str(rosters.id), "consumed_by", *transform_ref),
    }

    assert _node_refs(down) == {
        transform_ref,
        (table, str(scores.id)),
        (AssetKind.ENTITY.value, str(team.id)),
    }
    assert _edge_refs(down) == {
        (*transform_ref, "produces", table, str(scores.id)),
        (table, str(scores.id), "produces", AssetKind.ENTITY.value, str(team.id)),
    }
    names = {node["id"]: node["name"] for node in down["nodes"]}
    assert names[str(scores.id)] == "tlg_scores"
    assert names[str(team.id)] == "Badgers"


def test_transform_origin_graph_is_origin_only_before_first_run(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    transform = seed_transform(
        db_session,
        project,
        display_name="Never run",
        kind="sql",
        source_code="SELECT 1 AS id",
        inputs=[],
    )

    res = admin_client.get(f"/api/assets/transform/{transform.id}/lineage")

    assert res.status_code == 200, res.text
    body = res.json()
    assert body["origin"]["id"] == str(transform.id)
    assert body["edges"] == []
