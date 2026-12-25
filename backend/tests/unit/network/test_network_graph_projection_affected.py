"""Incremental graph component discovery and transaction-local inputs."""

from datetime import datetime, timezone

from sqlalchemy import text

import backend.core.network.projections.materialization as projection_materialization
from backend.core.network.projections.inputs_watermark import projection_inputs_as_of
from backend.core.network.projections.sql.affected import (
    prepare_projection_affected_entity_stage as _prepare_affected_entity_stage,
)
from backend.core.network.projections.sql.stages import prepare_projection_relationship_inputs
from backend.models.knowledge.entities import Entity
from backend.tests.unit.network.network_graph_projection_helpers import _seed_graph


def test_affected_stage_excludes_disconnected_component(db_session, project) -> None:
    """The recursive SQL scope includes the changed component only."""

    _ada, _lab, relationship = _seed_graph(db_session, project)
    first = projection_materialization.materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        prewarm_binary_artifacts=False,
    )
    db_session.commit()
    relationship.updated_at = datetime.now(timezone.utc)
    db_session.add(relationship)
    db_session.commit()
    params = {
        "project_id": project.id,
        "tenant_id": project.tenant_id,
        "current_project_branch_id": None,
        "projection_id": first.id,
        "inputs_as_of": projection_inputs_as_of(first.metadata_json),
        "entity_types": [],
        "excluded_entity_types": [],
        "excluded_prefixes": [],
    }
    prepare_projection_relationship_inputs(db_session, params)
    _prepare_affected_entity_stage(db_session, projection=first, params=params)
    assert (
        db_session.execute(
            text("SELECT count(*) FROM network_graph_projection_affected_entities")
        ).scalar_one()
        == 2
    )


def test_equal_high_water_timestamp_is_included(db_session, project) -> None:
    """Database timestamp ties cannot hide a changed source row."""

    _ada, _lab, relationship = _seed_graph(db_session, project)
    projection = projection_materialization.materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        prewarm_binary_artifacts=False,
    )
    db_session.commit()
    relationship.updated_at = projection_inputs_as_of(projection.metadata_json)
    db_session.add(relationship)
    db_session.commit()
    params = {
        "project_id": project.id,
        "tenant_id": project.tenant_id,
        "current_project_branch_id": None,
        "projection_id": projection.id,
        "inputs_as_of": projection_inputs_as_of(projection.metadata_json),
        "entity_types": [],
        "excluded_entity_types": [],
        "excluded_prefixes": [],
    }
    prepare_projection_relationship_inputs(db_session, params)
    _prepare_affected_entity_stage(db_session, projection=projection, params=params)
    assert (
        db_session.execute(
            text("SELECT count(*) FROM network_graph_projection_affected_entities")
        ).scalar_one()
        == 2
    )


def test_isolated_hard_delete_removes_committed_projection_node(db_session, project) -> None:
    """A deleted node with no edge still seeds the incremental deletion scope."""

    isolated = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Isolated",
    )
    db_session.add(isolated)
    db_session.commit()
    projection = projection_materialization.materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        prewarm_binary_artifacts=False,
    )
    db_session.commit()
    assert (
        db_session.execute(
            text("SELECT count(*) FROM network_graph_projection_nodes WHERE entity_id = :eid"),
            {"eid": isolated.id},
        ).scalar_one()
        == 1
    )

    db_session.delete(isolated)
    db_session.commit()
    projection_materialization.materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        prewarm_binary_artifacts=False,
    )
    db_session.commit()

    assert (
        db_session.execute(
            text("SELECT count(*) FROM network_graph_projection_nodes WHERE entity_id = :eid"),
            {"eid": isolated.id},
        ).scalar_one()
        == 0
    )
    assert projection.node_count == 0


def test_delta_refresh_requires_structural_signature(db_session, project) -> None:
    """Legacy rows cannot take the partial path without structural provenance."""

    _ada, _lab, _relationship = _seed_graph(db_session, project)
    projection = projection_materialization.materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        prewarm_binary_artifacts=False,
    )
    db_session.commit()
    projection.metadata_json = {}
    assert not projection_materialization._is_incremental_refresh(
        db_session, projection=projection, signature="new", is_new=False
    )
