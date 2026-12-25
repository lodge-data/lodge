"""Inherited source lineage survives the branch overlay without exposing other branches."""

import uuid

import pytest

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.assets.edges import AssetEdge
from backend.models.connectors.configs import ConnectorConfig
from backend.models.project_branches import ProjectBranch
from backend.models.tables.data_tables import DataTable
from backend.modules.assets import AssetKind
from backend.modules.lineage.service import upstream_of

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("read_surface", ["service", "api"])
def test_inherited_connector_chain_is_visible_and_scoped(
    admin_client, db_session, project, read_surface
):
    branches = [
        ProjectBranch(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name=f"Source branch {i}",
            status="active",
        )
        for i in range(2)
    ]
    db_session.add_all(branches)
    connector = ConnectorConfig(
        tenant_id=project.tenant_id,
        project_id=project.id,
        connector_type="http_dataset",
        display_name="Source connector",
        credentials_encrypted="unused-test-value",
    )
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Shared source",
        pg_table_name=f"shared_{uuid.uuid4().hex}",
    )
    db_session.add_all([connector, table])
    db_session.flush()
    inherited = AssetEdge(
        tenant_id=project.tenant_id,
        upstream_kind="connector",
        upstream_id=connector.id,
        downstream_kind="datatable",
        downstream_id=table.id,
        edge_type="produces",
        edge_metadata={"source_chain_test": "inherited"},
    )
    foreign_tenant = AssetEdge(
        tenant_id=uuid.uuid4(),
        upstream_kind="connector",
        upstream_id=connector.id,
        downstream_kind="datatable",
        downstream_id=table.id,
        edge_type="produces",
    )
    db_session.add_all([inherited, foreign_tenant])
    db_session.commit()
    with selected_branch_scope(branches[1].id):
        foreign_branch = AssetEdge(
            tenant_id=project.tenant_id,
            upstream_kind="connector",
            upstream_id=connector.id,
            downstream_kind="datatable",
            downstream_id=table.id,
            edge_type="produces",
        )
        db_session.add(foreign_branch)
        db_session.commit()
    if read_surface == "service":
        with selected_branch_scope(branches[0].id):
            observed = upstream_of(
                db_session,
                asset_kind=AssetKind.DATATABLE,
                asset_id=table.id,
                tenant_id=project.tenant_id,
            )
            assert [edge.id for edge in observed] == [inherited.id]
        return
    for headers in ({}, {"X-Lodge-Branch-Id": str(branches[0].id)}):
        response = admin_client.get(
            f"/api/assets/datatable/{table.id}/lineage",
            params={"direction": "upstream", "depth": 2},
            headers=headers,
        )
        assert response.status_code == 200, response.text
        payload = response.json()
        assert {node["id"] for node in payload["nodes"]} == {str(table.id), str(connector.id)}
        assert len(payload["edges"]) == 1
        assert payload["edges"][0]["id"] == str(inherited.id)
        assert payload["edges"][0]["edge_count"] == 1


@pytest.mark.parametrize("merged", [False, True])
def test_working_copy_lineage_reads_retained_sources(admin_client, db_session, project, merged):
    import backend.modules.ontology.identity_resolution as ir
    from backend.modules.project_branches.copy_on_write import ensure_working_copy
    from tests.unit.ontology.test_identity_resolution_revision_activation import _merge_pairs

    revision, winners, members = _merge_pairs(db_session, project, pairs=1)
    keeper, member = winners[0], members[0]
    if merged:
        ir.activate_entity_graph_revision(
            db_session, revision_id=revision.id, tenant_id=project.tenant_id
        )
    branch = ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name="lineage-copy")
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Retained evidence",
        pg_table_name=f"evidence_{uuid.uuid4().hex}",
    )
    db_session.add_all([branch, table])
    db_session.commit()
    with selected_branch_scope(branch.id):
        working = ensure_working_copy(
            db_session, keeper, resource_kind="entity", display_name=keeper.canonical_name
        )
        db_session.commit()
        working_id = working.id
    # Evidence remains attached to its original identity, including evidence
    # arriving after the copy. Reads may not require copying or rewriting it.
    source_id = member.id if merged else keeper.id
    edge = AssetEdge(
        tenant_id=project.tenant_id,
        upstream_kind="datatable",
        upstream_id=table.id,
        downstream_kind="entity",
        downstream_id=source_id,
        edge_type="produces",
        locator={"row_key": "retained-row"},
    )
    db_session.add(edge)
    db_session.commit()
    response = admin_client.get(
        f"/api/assets/entity/{working_id}/lineage",
        params={"direction": "upstream", "depth": 1},
        headers={"X-Lodge-Branch-Id": str(branch.id)},
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert {node["id"] for node in payload["nodes"]} == {str(working_id), str(table.id)}
    assert len(payload["edges"]) == 1
    assert payload["edges"][0]["downstream_id"] == str(working_id)
    assert payload["edges"][0]["granular_edge_sample_id"] == str(edge.id)
    assert payload["edges"][0]["has_locator_provenance"] is True
    for surface in ("trace", "upstream-evidence"):
        response = admin_client.get(
            f"/api/assets/entity/{working_id}/{surface}",
            params={"direction": "upstream", "depth": 1},
            headers={"X-Lodge-Branch-Id": str(branch.id)},
        )
        assert response.status_code == 200, response.text
        result = response.json()
        assert {node["id"] for node in result["nodes"]} == {str(working_id), str(table.id)}
        assert len(result["edges"]) == 1
        assert result["edges"][0]["downstream_id"] == str(working_id)
        assert result["edges"][0]["evidence"]["edge_id"] == str(edge.id)
    db_session.refresh(edge)
    assert edge.downstream_id == source_id
