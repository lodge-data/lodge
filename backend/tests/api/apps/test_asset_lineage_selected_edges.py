"""A partial graph retains recorded dependencies between its selected assets."""

from __future__ import annotations

import time
import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import event

import backend.main  # noqa: F401
from backend.api.asset_lineage_graph import edges as graph
from backend.core.middleware.principal_context import AccessPrincipal
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.transforms.lineage import emit_transform_lineage
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_ACCEPTED,
    EntityResolutionDecision,
)
from backend.models.pipelines.definitions import ManagedPipelineDefinition
from backend.models.project_branches import ProjectBranch
from backend.modules.assets import AssetKind
from backend.modules.lineage import record_edge
from backend.modules.ontology.identity_resolution import (
    activate_entity_graph_revision,
    create_entity_graph_revision,
)
from backend.modules.permissions import add_member
from backend.tests.api.apps.asset_lineage_helpers import seed_historical_edge
from backend.tests.api.network.test_transform_asset_lineage_graph import _edge_refs, _node_refs
from backend.tests.support.guest_access import define_dimension, grant_principal, restrict_record
from backend.tests.unit.pipelines.transform_lineage_helpers import seed_input, seed_transform

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


@pytest.fixture
def dependency_chain(db_session, project):
    inputs = [
        seed_input(db_session, project, suffix=f"selected_input_{index}", rows=[])
        for index in range(2)
    ]
    output = seed_input(db_session, project, suffix="selected_output", rows=[])
    outside = seed_input(db_session, project, suffix="outside_selection", rows=[])
    transform = seed_transform(
        db_session,
        project,
        display_name="Combine sources",
        kind="sql",
        source_code="SELECT 1 AS id",
        inputs=[{"kind": "datatable", "id": str(table.id)} for table in inputs],
    )
    emit_transform_lineage(
        db_session,
        transform,
        output_asset_kind="datatable",
        output_asset_id=output.id,
        row_count=0,
    )
    entity = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="record",
        canonical_name="Combined record",
    )
    pipelines = [
        ManagedPipelineDefinition(
            project_id=project.id, tenant_id=project.tenant_id, name=f"Source flow {index}"
        )
        for index in range(2)
    ]
    db_session.add_all([entity, *pipelines])
    db_session.flush()
    record_edge(
        db_session,
        upstream_kind=AssetKind.DATATABLE,
        upstream_id=output.id,
        downstream_kind=AssetKind.ENTITY,
        downstream_id=entity.id,
        edge_type="produces",
    )
    for pipeline in pipelines:
        for kind, target, edge_type in (
            (AssetKind.DATATABLE, output, "produces"),
            (AssetKind.TRANSFORM, transform, "runs"),
        ):
            record_edge(
                db_session,
                upstream_kind=AssetKind.WORKFLOW_AUTOMATION,
                upstream_id=pipeline.id,
                downstream_kind=kind,
                downstream_id=target.id,
                edge_type=edge_type,
            )
    record_edge(
        db_session,
        upstream_kind=AssetKind.DATATABLE,
        upstream_id=outside.id,
        downstream_kind=AssetKind.DATATABLE,
        downstream_id=inputs[0].id,
        edge_type="derived_from",
    )
    db_session.commit()
    return SimpleNamespace(
        inputs=inputs,
        output=output,
        outside=outside,
        transform=transform,
        entity=entity,
        pipelines=pipelines,
    )


def _stop_after_selection(monkeypatch):
    clock = [0.0]
    calls = []
    real_read = graph.asset_level_edges_for_frontier

    def read(*args, **kwargs):
        started = time.perf_counter()
        statements = []
        engine = args[0].get_bind().engine

        def capture(*args):
            statements.append(args[2])

        event.listen(engine, "before_cursor_execute", capture)
        try:
            result = real_read(*args, **kwargs)
        finally:
            event.remove(engine, "before_cursor_execute", capture)
        calls.append(
            {
                "seconds": time.perf_counter() - started,
                "queries": len(statements),
                "edge_groups": len(result),
            }
        )
        if len(calls) == 2:
            clock[0] = 2.0
        return result

    monkeypatch.setattr(graph, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(graph, "asset_level_edges_for_frontier", read)
    return calls


def test_timed_out_entity_graph_keeps_selected_transform_dependencies(
    admin_client,
    dependency_chain,
    monkeypatch,
    record_property,
):
    chain = dependency_chain
    calls = _stop_after_selection(monkeypatch)
    response = admin_client.get(
        f"/api/assets/entity/{chain.entity.id}/lineage",
        params={"direction": "upstream", "depth": 4, "max_ms": 1000},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    table, transform = "datatable", ("transform", str(chain.transform.id))
    assert body["limits"]["time_limit_reached"]
    assert body["limits"]["elapsed_ms"] == 2000
    assert len(body["nodes"]) == 7
    assert (table, str(chain.outside.id)) not in _node_refs(body)
    assert len(body["edges"]) == 10
    assert {
        (table, str(source.id), "consumed_by", *transform) for source in chain.inputs
    } <= _edge_refs(body)
    assert {
        ("workflow_automation", str(pipeline.id), "runs", *transform)
        for pipeline in chain.pipelines
    } <= _edge_refs(body)
    record_property("frontier_query_seconds", calls)
    assert [call["queries"] for call in calls] == [3, 3, 1]
    assert calls[-1]["edge_groups"] == 4


def test_depth_boundary_does_not_expand_selected_neighbors(admin_client, dependency_chain):
    chain = dependency_chain
    response = admin_client.get(
        f"/api/assets/datatable/{chain.output.id}/lineage",
        params={"direction": "upstream", "depth": 1},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert len(body["nodes"]) == 6
    assert len(body["edges"]) == 5
    assert all(edge["downstream_id"] == str(chain.output.id) for edge in body["edges"])


@pytest.mark.parametrize("max_nodes,max_edges,expected_edges", [(7, 450, 10), (150, 8, 8)])
def test_selected_links_share_node_and_edge_caps(
    admin_client,
    dependency_chain,
    monkeypatch,
    max_nodes,
    max_edges,
    expected_edges,
):
    chain = dependency_chain
    _stop_after_selection(monkeypatch)
    response = admin_client.get(
        f"/api/assets/entity/{chain.entity.id}/lineage",
        params={
            "direction": "upstream",
            "depth": 4,
            "max_ms": 1000,
            "max_nodes": max_nodes,
            "max_edges": max_edges,
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert len(body["nodes"]) == 7
    assert len(body["edges"]) == expected_edges
    assert body["limits"]["time_limit_reached"]
    assert body["limits"]["edge_limit_reached"] == (max_edges == 8)


def test_completed_selected_frontiers_need_no_completion_read(
    admin_client,
    dependency_chain,
    monkeypatch,
):
    calls = []
    real_read = graph.asset_level_edges_for_frontier

    def read(*args, **kwargs):
        calls.append(kwargs)
        return real_read(*args, **kwargs)

    monkeypatch.setattr(graph, "asset_level_edges_for_frontier", read)
    response = admin_client.get(
        f"/api/assets/entity/{dependency_chain.entity.id}/lineage",
        params={"direction": "upstream", "depth": 4, "max_nodes": 7},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["limits"]["node_limit_reached"]
    assert not body["limits"]["time_limit_reached"]
    assert len(body["nodes"]) == 7 and len(body["edges"]) == 10
    assert all("neighbor_refs" not in call for call in calls)


def test_merged_entity_self_group_does_not_consume_completion_allowance(
    admin_client,
    dependency_chain,
    project,
    db_session,
    monkeypatch,
):
    canonical = dependency_chain.entity
    member = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="record",
        canonical_name="Alternate source identity",
    )
    db_session.add(member)
    db_session.flush()
    record_edge(
        db_session,
        upstream_kind=AssetKind.ENTITY,
        upstream_id=member.id,
        downstream_kind=AssetKind.ENTITY,
        downstream_id=canonical.id,
        edge_type="derived_from",
    )
    decision = EntityResolutionDecision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="record",
        pair_key=":".join(sorted((str(canonical.id), str(member.id)))),
        source_entity_id=canonical.id,
        candidate_entity_id=member.id,
        source_entity_snapshot={"id": str(canonical.id)},
        candidate_entity_snapshot={"id": str(member.id)},
        source_kind="test",
        evidence_label="same_entity",
        evidence_value="1",
        status=RESOLUTION_DECISION_ACCEPTED,
        protected=True,
        winner_entity_id=canonical.id,
        retired_entity_id=member.id,
        resolved_outcome="same_entity",
    )
    db_session.add(decision)
    db_session.flush()
    revision = create_entity_graph_revision(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_kind="test",
        source_decision_ids=[decision.id],
    )
    activate_entity_graph_revision(db_session, revision_id=revision.id, tenant_id=project.tenant_id)
    db_session.commit()
    _stop_after_selection(monkeypatch)
    response = admin_client.get(
        f"/api/assets/entity/{canonical.id}/lineage",
        params={"direction": "upstream", "depth": 4, "max_edges": 9, "max_ms": 1000},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["limits"]["time_limit_reached"]
    assert body["limits"]["edge_limit_reached"]
    assert len(body["nodes"]) == 7
    assert len(body["edges"]) == 9
    assert any(edge["edge_type"] == "runs" for edge in body["edges"])
    assert all(
        not (
            edge["upstream_kind"] == edge["downstream_kind"] == "entity"
            and edge["upstream_id"] == edge["downstream_id"]
        )
        for edge in body["edges"]
    )


def test_selected_links_do_not_disclose_a_restricted_transform(
    user_client,
    normal_user,
    dependency_chain,
    project,
    db_session,
    monkeypatch,
):
    chain = dependency_chain
    transform_id, actor_id = chain.transform.id, normal_user.id
    add_member(db_session, project_id=project.id, user_id=normal_user.id, role="viewer")
    keys = define_dimension(db_session, project, "source-team", ["staff"])
    restrict_record(db_session, keys, "transforms", chain.transform.id, "staff")
    db_session.commit()
    _stop_after_selection(monkeypatch)
    path = f"/api/assets/entity/{chain.entity.id}/lineage"
    params = {"direction": "upstream", "depth": 4, "max_ms": 1000}
    denied = user_client.get(path, params=params)
    assert denied.status_code == 200, denied.text
    assert str(transform_id) not in denied.text
    assert "Combine sources" not in denied.text
    grant_principal(db_session, keys, AccessPrincipal("user", str(actor_id)), "staff")
    db_session.commit()
    shown = user_client.get(path, params=params)
    assert shown.status_code == 200, shown.text
    assert ("transform", str(transform_id)) in _node_refs(shown.json())
    assert len(shown.json()["edges"]) == 11  # the full walk also reaches the outside source


def test_selected_link_counts_exclude_foreign_tenant_and_branch(
    admin_client,
    dependency_chain,
    project,
    db_session,
    monkeypatch,
):
    chain = dependency_chain
    branches = [
        ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name=f"Scope {i}")
        for i in range(2)
    ]
    db_session.add_all(branches)
    db_session.flush()
    refs = dict(
        upstream_kind=AssetKind.DATATABLE,
        upstream_id=chain.inputs[0].id,
        downstream_kind=AssetKind.TRANSFORM,
        downstream_id=chain.transform.id,
        edge_type="consumed_by",
    )
    foreign_tenant = seed_historical_edge(db_session, tenant_id=uuid.uuid4(), **refs)
    foreign_ids = {str(foreign_tenant.id)}
    with selected_branch_scope(branches[1].id):
        foreign_branch = record_edge(db_session, tenant_id=project.tenant_id, **refs)
        foreign_ids.add(str(foreign_branch.id))
        db_session.commit()
    for headers in ({}, {"X-Lodge-Branch-Id": str(branches[0].id)}):
        with monkeypatch.context() as scoped_patch:
            _stop_after_selection(scoped_patch)
            response = admin_client.get(
                f"/api/assets/entity/{chain.entity.id}/lineage",
                params={"direction": "upstream", "depth": 4, "max_ms": 1000},
                headers=headers,
            )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["limits"]["time_limit_reached"]
        assert len(body["edges"]) == 10
        links = [edge for edge in body["edges"] if edge["edge_type"] == "consumed_by"]
        assert len(links) == 2
        assert all(edge["edge_count"] == 1 and edge["id"] not in foreign_ids for edge in links)
