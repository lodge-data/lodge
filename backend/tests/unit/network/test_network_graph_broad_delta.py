"""Broad graph deltas reconcile fully without recursive component discovery."""
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text

from backend.core.network.projections import materialization
from backend.core.network.projections.sql import core
from backend.core.network.projections.sql.affected import changed_relationship_probe
from backend.models.workspaces.network_graph_projections import NetworkGraphProjection
from backend.tests.unit.network.network_graph_projection_helpers import _seed_graph


@pytest.mark.parametrize('old_edges,changed,expected', [(0,0,(0,1)),(0,1,(1,1)),
    (10,1,(1,1)),(11,1,(1,2)),(11,2,(2,2)),(100,30,(10,10)),
    (1_000_000,2,(2,50_000))])
def test_probe_stops_at_threshold_and_includes_timestamp_ties(
    db_session, old_edges, changed, expected
):
    now = datetime.now(timezone.utc)
    db_session.execute(text('CREATE TEMP TABLE network_graph_projection_relationship_inputs '
                            '(updated_at timestamptz) ON COMMIT DROP'))
    db_session.execute(text('INSERT INTO network_graph_projection_relationship_inputs '
                            'SELECT :updated FROM generate_series(1,:n)'),
                       {'updated': now, 'n': changed})
    db_session.execute(text('INSERT INTO network_graph_projection_relationship_inputs '
                            'VALUES (:old)'), {'old': now-timedelta(seconds=1)})
    projection = NetworkGraphProjection(edge_count=old_edges)
    assert changed_relationship_probe(db_session, projection=projection,
        params={'inputs_as_of': now}) == expected


def test_broad_refresh_reuses_inputs_preserves_rows_and_runs_layout_decision(
    db_session, project, monkeypatch
):
    _, _, relationship = _seed_graph(db_session, project)
    projection = materialization.materialize_network_graph_projection(
        db_session, project_id=project.id, tenant_id=project.tenant_id,
        prewarm_binary_artifacts=False)
    db_session.commit()
    before = db_session.execute(text('SELECT entity_id,x,y,updated_at '
        'FROM network_graph_projection_nodes WHERE projection_id=:pid ORDER BY entity_id'),
        {'pid': projection.id}).all()
    relationship.updated_at = datetime.now(timezone.utc)
    db_session.add(relationship)
    db_session.commit()
    actual_prepare = core._prepare_affected_entity_stage
    observed = []

    def prepare(session, *, projection, params):
        assert params['affected_only'] is False
        observed.append('full')
        return actual_prepare(session, projection=projection, params=params)

    monkeypatch.setattr(core, '_prepare_affected_entity_stage', prepare)
    actual_layout = materialization.run_layout_stage

    def layout(session, **kwargs):
        assert kwargs['affected_only'] is False
        return actual_layout(session, **kwargs)

    monkeypatch.setattr(materialization, 'run_layout_stage', layout)
    materialization.materialize_network_graph_projection(
        db_session, project_id=project.id, tenant_id=project.tenant_id,
        prewarm_binary_artifacts=False)
    assert observed == ['full']
    assert db_session.execute(text('SELECT entity_id,x,y,updated_at '
        'FROM network_graph_projection_nodes WHERE projection_id=:pid ORDER BY entity_id'),
        {'pid': projection.id}).all() == before
    assert projection.edge_count == 1
    assert projection.metadata_json['row_refresh_selection'] == {
        'mode':'broad_relationship_delta_full','changed_relationships_observed':1,
        'broad_threshold':1,'count_is_lower_bound':True}
    assert projection.metadata_json['layout_reused_topology'] == 1


@pytest.mark.parametrize("entity_only", [False, True])
def test_small_delta_keeps_component_discovery(db_session, project, monkeypatch, entity_only):
    from backend.models.knowledge.entities import EntityRelationship

    source, target, relationship = _seed_graph(db_session, project)
    db_session.add_all([
        EntityRelationship(tenant_id=project.tenant_id, project_id=project.id,
            from_entity_id=source.id, to_entity_id=target.id, relationship_type='works_at')
        for _ in range(19)
    ])
    db_session.commit()
    projection = materialization.materialize_network_graph_projection(
        db_session, project_id=project.id, tenant_id=project.tenant_id,
        prewarm_binary_artifacts=False)
    db_session.commit()
    assert projection.edge_count == 20
    if entity_only:
        source.mention_count += 1
        source.updated_at = datetime.now(timezone.utc)
        db_session.add(source)
    else:
        relationship.updated_at = datetime.now(timezone.utc)
        db_session.add(relationship)
    db_session.commit()
    actual_prepare = core._prepare_affected_entity_stage
    observed = []

    def prepare(session, *, projection, params):
        assert params['affected_only'] is True
        observed.append('incremental')
        return actual_prepare(session, projection=projection, params=params)

    monkeypatch.setattr(core, '_prepare_affected_entity_stage', prepare)
    materialization.materialize_network_graph_projection(
        db_session, project_id=project.id, tenant_id=project.tenant_id,
        prewarm_binary_artifacts=False)
    assert observed == ['incremental']
    assert projection.edge_count == 20
    assert projection.metadata_json['row_refresh_selection'] == {
        'mode': 'incremental', 'changed_relationships_observed': 0 if entity_only else 1,
        'broad_threshold': 2, 'count_is_lower_bound': False}
