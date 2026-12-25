"""A projection's freshness follows its build watermark, not its row timestamp.

The row is rewritten after a build by placement passes and by every map window
it caches. Those writes moved ``updated_at`` past entities created before them,
so the map called a projection fresh that was missing them and an incremental
rebuild did not pick them up.
"""

from __future__ import annotations

from sqlalchemy import text

import backend.core.network.projections.materialization as projection_materialization
from backend.api.network.projection_state import _projection_status
from backend.core.network.projections.binary.cache_metadata import (
    update_projection_binary_metadata,
)
from backend.core.network.projections.inputs_watermark import (
    INPUTS_AS_OF_KEY,
    projection_inputs_as_of,
)
from backend.models.knowledge.entities import Entity
from backend.tests.unit.network.network_graph_projection_helpers import _seed_graph


def _build(db_session, project):
    projection = projection_materialization.materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        prewarm_binary_artifacts=False,
    )
    db_session.commit()
    return projection


def _node_count_for(db_session, entity_id) -> int:
    return db_session.execute(
        text("SELECT count(*) FROM network_graph_projection_nodes WHERE entity_id = :eid"),
        {"eid": entity_id},
    ).scalar_one()


def test_build_records_watermark_before_reading_inputs(db_session, project) -> None:
    _seed_graph(db_session, project)
    projection = _build(db_session, project)

    watermark = projection_inputs_as_of(projection.metadata_json)
    assert watermark is not None
    assert watermark <= projection.updated_at


def test_entity_created_before_a_cached_window_still_reaches_the_projection(
    db_session, project
) -> None:
    _seed_graph(db_session, project)
    projection = _build(db_session, project)
    late = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Created after the build",
    )
    db_session.add(late)
    db_session.commit()
    # Opening the map caches a viewport window into the projection row. That
    # rewrite is what used to make the projection look newer than ``late``.
    update_projection_binary_metadata(
        db_session,
        projection=projection,
        metadata={**(projection.metadata_json or {}), "binary_render_windows": {}},
    )
    db_session.commit()
    db_session.refresh(projection)
    db_session.refresh(late)
    assert projection.updated_at > late.updated_at

    _, status, _ = _projection_status(
        db_session, project_id=project.id, tenant_id=project.tenant_id
    )
    assert status == "stale"

    _build(db_session, project)
    assert _node_count_for(db_session, late.id) == 1
    _, status, _ = _projection_status(
        db_session, project_id=project.id, tenant_id=project.tenant_id
    )
    assert status == "fresh"


def test_projection_without_watermark_is_stale_and_rebuilds_fully(db_session, project) -> None:
    _seed_graph(db_session, project)
    projection = _build(db_session, project)
    legacy = {
        key: value
        for key, value in (projection.metadata_json or {}).items()
        if key != INPUTS_AS_OF_KEY
    }
    update_projection_binary_metadata(db_session, projection=projection, metadata=legacy)
    db_session.commit()

    _, status, _ = _projection_status(
        db_session, project_id=project.id, tenant_id=project.tenant_id
    )
    assert status == "stale"
    assert not projection_materialization._is_incremental_refresh(
        db_session,
        projection=projection,
        signature="changed",
        is_new=False,
        structural_signature=(projection.metadata_json or {}).get("structural_signature"),
    )

    rebuilt = _build(db_session, project)
    assert projection_inputs_as_of(rebuilt.metadata_json) is not None
