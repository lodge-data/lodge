"""A geographic read must not queue behind the graph materializer."""

from __future__ import annotations

import time
import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session

import backend.core.network.projections.geo_placement as geo_placement
from backend.models.projects.projects import Project
from backend.models.workspaces.network_graph_projections import NetworkGraphProjection

pytestmark = pytest.mark.integration


def _projection(session: Session, project: Project) -> NetworkGraphProjection:
    projection = NetworkGraphProjection(
        id=uuid.uuid4(),
        project_id=project.id,
        tenant_id=project.tenant_id,
        graph_signature="pending",
        layout_algorithm="test",
        node_count=1,
        edge_count=0,
        metadata_json={},
    )
    session.add(projection)
    session.commit()
    session.refresh(projection)
    return projection


def test_a_busy_projection_serves_the_read_and_hands_placement_to_the_worker(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    projection = _projection(db_session, project)
    enqueued: list[uuid.UUID] = []
    monkeypatch.setattr(geo_placement, "_placement_signature_is_current", lambda *_a, **_k: False)
    monkeypatch.setattr(geo_placement, "geo_work_fits_inline", lambda _p: True)
    monkeypatch.setattr(
        "backend.modules.ontology.geo.elevation_enqueue.enqueue_project_geo_refresh",
        lambda project_id: enqueued.append(project_id),
    )
    applied: list[bool] = []
    monkeypatch.setattr(
        geo_placement, "apply_geo_placement", lambda *_a, **_k: applied.append(True)
    )

    lock_key = f"network_graph_projection:{project.tenant_id or ''}:{project.id}"
    writer = db_session.get_bind().engine.connect()
    writer_txn = writer.begin()
    try:
        # The materializer's hold: the projection lock and a row lock.
        writer.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"), {"k": lock_key}
        )
        writer.execute(
            text("SELECT id FROM network_graph_projections WHERE id = :id FOR UPDATE"),
            {"id": projection.id},
        )
        started = time.monotonic()
        current = geo_placement.refresh_geo_placement_for_read(db_session, projection=projection)
        elapsed = time.monotonic() - started
    finally:
        writer_txn.rollback()
        writer.close()
    db_session.rollback()

    assert current is False
    assert elapsed < 2
    assert applied == []
    assert enqueued == [project.id]

    # Uncontended, the small pass still runs inline on the read.
    db_session.refresh(projection)
    assert geo_placement.refresh_geo_placement_for_read(db_session, projection=projection) is True
    assert applied == [True]
