"""The full upstream lineage read reaches the original source, however deep."""

import uuid
from datetime import datetime, timezone

import pytest

from backend.models.assets.edges import AssetEdge
from backend.models.connectors.configs import ConnectorConfig
from backend.models.knowledge.entities import Entity
from backend.models.tables.data_tables import DataTable

pytestmark = pytest.mark.integration

CHAIN_TABLES = 5


def _edge(project, upstream, downstream, edge_type, **extra) -> AssetEdge:
    return AssetEdge(
        tenant_id=extra.pop("tenant_id", project.tenant_id),
        upstream_kind=upstream[0],
        upstream_id=upstream[1],
        downstream_kind=downstream[0],
        downstream_id=downstream[1],
        edge_type=edge_type,
        **extra,
    )


def _table(project, name: str) -> DataTable:
    return DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name=name,
        pg_table_name=f"chain_{uuid.uuid4().hex}",
    )


def _entity(project, name: str) -> Entity:
    now = datetime.now(timezone.utc)
    return Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="athlete",
        canonical_name=name,
        aliases=[],
        properties={},
        mention_count=1,
        source_documents=[],
        created_at=now,
        updated_at=now,
    )


def _connector(project, name: str) -> ConnectorConfig:
    return ConnectorConfig(
        tenant_id=project.tenant_id,
        project_id=project.id,
        connector_type="http_dataset",
        display_name=name,
        credentials_encrypted="unused-test-value",
    )


@pytest.fixture
def deep_chain(db_session, project):
    """connector -> table 1 -> ... -> table 5 -> entity: six hops, with a cycle."""

    connector = _connector(project, "Original sheet")
    stray = _connector(project, "Other tenant connector")
    tables = [_table(project, f"Chain table {i + 1}") for i in range(CHAIN_TABLES)]
    entity = _entity(project, "Isaac Example")
    db_session.add_all([connector, stray, *tables, entity])
    db_session.flush()
    refs = [("datatable", table.id) for table in tables]
    edges = [_edge(project, ("connector", connector.id), refs[0], "produces")]
    edges += [
        _edge(project, upstream, downstream, "derived_from")
        for upstream, downstream in zip(refs, refs[1:])
    ]
    # Run-per-edge fan-in groups into one link with its count.
    edges += [
        _edge(project, refs[-1], ("entity", entity.id), "produces", locator={"row": i})
        for i in range(3)
    ]
    # Table 3 also feeds table 1: a cycle the walk must survive.
    edges.append(_edge(project, refs[2], refs[0], "derived_from"))
    # Another tenant's edge into the chain is never followed.
    edges.append(
        _edge(project, ("connector", stray.id), refs[0], "produces", tenant_id=uuid.uuid4())
    )
    db_session.add_all(edges)
    db_session.commit()
    return {"connector": connector, "stray": stray, "tables": tables, "entity": entity}


def _upstream(admin_client, entity_id, **params):
    return admin_client.get(
        f"/api/assets/entity/{entity_id}/lineage",
        params={"direction": "upstream", **params},
    )


def test_full_upstream_reaches_the_original_source_through_a_cycle(admin_client, deep_chain):
    response = _upstream(admin_client, deep_chain["entity"].id, full="true")

    assert response.status_code == 200, response.text
    payload = response.json()
    depths = {node["id"]: node["depth"] for node in payload["nodes"]}
    tables = deep_chain["tables"]
    expected = {str(deep_chain["entity"].id): 0, str(deep_chain["connector"].id): 6}
    expected.update({str(table.id): CHAIN_TABLES - i for i, table in enumerate(tables)})
    assert depths == expected
    assert str(deep_chain["stray"].id) not in depths
    links = {
        (edge["upstream_id"], edge["downstream_id"], edge["edge_type"]): edge["edge_count"]
        for edge in payload["edges"]
    }
    assert links[(str(tables[-1].id), str(deep_chain["entity"].id), "produces")] == 3
    assert (str(tables[2].id), str(tables[0].id), "derived_from") in links
    assert (str(deep_chain["connector"].id), str(tables[0].id), "produces") in links
    assert len(links) == CHAIN_TABLES + 2
    limits = payload["limits"]
    assert limits["depth"] == 6
    assert not (
        limits["node_limit_reached"] or limits["edge_limit_reached"] or limits["time_limit_reached"]
    )


def test_bounded_walk_stops_where_the_full_walk_does_not(admin_client, deep_chain):
    bounded = _upstream(admin_client, deep_chain["entity"].id, depth=2).json()
    full = _upstream(admin_client, deep_chain["entity"].id, full="true", depth=2).json()

    connector_id = str(deep_chain["connector"].id)
    assert connector_id not in {node["id"] for node in bounded["nodes"]}
    assert connector_id in {node["id"] for node in full["nodes"]}


def test_full_walk_is_upstream_only(admin_client, deep_chain):
    response = admin_client.get(
        f"/api/assets/entity/{deep_chain['entity'].id}/lineage",
        params={"direction": "downstream", "full": "true"},
    )

    assert response.status_code == 422


def test_full_upstream_follows_a_merged_entity_met_mid_chain(admin_client, db_session, project):
    import backend.modules.ontology.identity_resolution as ir
    from tests.unit.ontology.test_identity_resolution_revision_activation import _merge_pairs

    revision, winners, members = _merge_pairs(db_session, project, pairs=1)
    ir.activate_entity_graph_revision(
        db_session, revision_id=revision.id, tenant_id=project.tenant_id
    )
    keeper, member = winners[0], members[0]
    origin = _entity(project, "Downstream record")
    source = _table(project, "Merged record source")
    connector = _connector(project, "Merged record connector")
    db_session.add_all([origin, source, connector])
    db_session.flush()
    db_session.add_all(
        [
            _edge(project, ("entity", keeper.id), ("entity", origin.id), "derived_from"),
            # The absorbed record keeps its own evidence edge.
            _edge(project, ("datatable", source.id), ("entity", member.id), "produces"),
            _edge(project, ("connector", connector.id), ("datatable", source.id), "produces"),
        ]
    )
    db_session.commit()

    response = _upstream(admin_client, origin.id, full="true")

    assert response.status_code == 200, response.text
    payload = response.json()
    depths = {node["id"]: node["depth"] for node in payload["nodes"]}
    assert depths == {
        str(origin.id): 0,
        str(keeper.id): 1,
        str(source.id): 2,
        str(connector.id): 3,
    }
    assert {(edge["upstream_id"], edge["downstream_id"]) for edge in payload["edges"]} == {
        (str(keeper.id), str(origin.id)),
        (str(source.id), str(keeper.id)),
        (str(connector.id), str(source.id)),
    }


def test_full_walk_past_the_gateway_budget_answers_retry_not_a_partial_chain(
    admin_client, deep_chain, monkeypatch
):
    import backend.api.ontology.read_budget as read_budget

    # A budget already spent: the walk's first statement is refused.
    monkeypatch.setattr(read_budget, "READ_BUDGET_SECONDS", 0.0)

    response = _upstream(admin_client, deep_chain["entity"].id, full="true")

    assert response.status_code == 503
    assert response.headers["Retry-After"] == "5"
