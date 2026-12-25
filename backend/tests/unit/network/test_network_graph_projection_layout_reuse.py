"""When the layout stage is allowed to keep the coordinates it already has.

The skip is the difference between a settled 919k-node project costing one
aggregate scan and costing a full re-layout, so what does and does not license
it -- topology, and the identity of the engine that produced the stored
coordinates -- is contracted here.
"""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import text
from sqlmodel import Session

import backend.core.network.projections.layout.materialize as layout_materialization
import backend.core.network.projections.layout.plan as projection_layout_plan
import backend.core.network.projections.materialization as projection_materialization
from backend.core.network.projections.contracts import (
    NETWORK_GRAPH_LAYOUT_NODE_ENGINE,
    NETWORK_GRAPH_LAYOUT_PYTHON_ENGINE,
)
from backend.core.network.projections.layout.signature import (
    layout_signature,
    layout_topology_digest,
)
from backend.core.network.projections.sql.stages import (
    prepare_projection_full_refresh_affected_entity_stage,
)
from backend.models.knowledge.entities import EntityRelationship
from backend.models.projects.projects import Project
from backend.tests.unit.network.network_projection_layout_helpers import (
    chain_projection,
    coordinates,
    seed_layout_project,
)

pytestmark = pytest.mark.unit


def test_unchanged_topology_reuses_coordinates_instead_of_relaying_out(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Relationship churn that moves no endpoint must not re-run the layout.

    This is the shape that can dead-letter a large project: bundled
    observations re-observed on endpoint pairs the graph already had, which
    moves the graph signature (rows are rebuilt) without moving one node.
    """

    entities, projection = seed_layout_project(db_session, project)
    assert projection.metadata_json["layout_mode"] == "multilevel_force"
    first_signature = projection.metadata_json["layout_signature"]
    first_coordinates = coordinates(db_session, projection.id)

    db_session.execute(
        text("UPDATE entities SET updated_at = now() + interval '1 second' WHERE project_id = :p"),
        {"p": project.id},
    )
    db_session.commit()

    def fail_layout(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("unchanged topology must not re-run the layout")

    monkeypatch.setattr(projection_layout_plan, "_apply_stable_layout", fail_layout)
    reused = projection_materialization.materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        prewarm_binary_artifacts=False,
    )
    db_session.commit()

    assert reused.metadata_json["layout_reused_topology"] == 1
    assert reused.metadata_json["layout_skipped"] == 1
    assert reused.metadata_json["layout_signature"] == first_signature
    assert coordinates(db_session, reused.id) == first_coordinates
    assert entities


def test_a_new_endpoint_pair_still_runs_the_layout(
    db_session: Session,
    project: Project,
) -> None:
    """A real topology change must never be mistaken for churn."""

    entities, projection = seed_layout_project(db_session, project)
    first_signature = projection.metadata_json["layout_signature"]
    first_coordinates = coordinates(db_session, projection.id)

    db_session.add(
        EntityRelationship(
            tenant_id=project.tenant_id,
            project_id=project.id,
            from_entity_id=entities[3].id,
            to_entity_id=entities[0].id,
            relationship_type="knows",
            properties={},
        )
    )
    db_session.commit()

    relaid = projection_materialization.materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        prewarm_binary_artifacts=False,
    )
    db_session.commit()

    assert "layout_reused_topology" not in relaid.metadata_json
    assert relaid.metadata_json["layout_signature"] != first_signature
    assert coordinates(db_session, relaid.id) != first_coordinates


def test_an_incremental_generation_with_nothing_affected_skips_the_layout(
    db_session: Session,
    project: Project,
) -> None:
    _entities, projection = seed_layout_project(db_session, project)
    before = coordinates(db_session, projection.id)
    prepare_projection_full_refresh_affected_entity_stage(db_session)

    stats = layout_materialization.apply_stable_layout(
        db_session, projection=projection, affected_only=True
    )

    assert stats["layout_skipped"] == 1
    assert stats["layout_updated_nodes"] == 0
    assert coordinates(db_session, projection.id) == before


def test_a_fallback_layout_is_not_frozen_once_the_node_engine_returns(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Approximation coordinates must go stale, not become permanent.

    A settled project's topology never changes again, so a skip keyed on
    topology alone would keep the numpy approximation's coordinates forever
    while every neighbouring project got real physics.
    """

    projection = chain_projection(db_session, project, node_count=64)
    digest = layout_topology_digest(db_session, projection_id=projection.id)
    monkeypatch.setattr(
        projection_layout_plan,
        "expected_layout_engine",
        lambda: NETWORK_GRAPH_LAYOUT_NODE_ENGINE,
    )

    relaid = projection_layout_plan.run_layout_stage(
        db_session,
        projection=projection,
        node_count=64,
        affected_only=False,
        previous_layout_signature=layout_signature(
            digest, engine=NETWORK_GRAPH_LAYOUT_PYTHON_ENGINE
        ),
    )

    assert "layout_reused_topology" not in relaid
    assert relaid["layout_engine"] in (
        NETWORK_GRAPH_LAYOUT_NODE_ENGINE,
        NETWORK_GRAPH_LAYOUT_PYTHON_ENGINE,
    )
    # The stored signature names the engine that actually ran, not the expected
    # one, so a Node engine that died mid-run leaves its output visibly stale.
    assert relaid["layout_signature"] == layout_signature(
        digest, engine=str(relaid["layout_engine"])
    )

    reused = projection_layout_plan.run_layout_stage(
        db_session,
        projection=projection,
        node_count=64,
        affected_only=False,
        previous_layout_signature=layout_signature(digest, engine=NETWORK_GRAPH_LAYOUT_NODE_ENGINE),
    )

    assert reused["layout_reused_topology"] == 1
