from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.modules.events.bus import build_domain_event, publish_and_persist
from backend.modules.realtime.operational_map_stream import (
    OperationalMapCursor,
    list_operational_map_invalidations,
    tail_operational_map_cursor,
)

pytestmark = pytest.mark.unit


def _event(
    session: Session,
    project: Project,
    *,
    verb: str,
    emitted_at: datetime,
) -> None:
    publish_and_persist(
        session,
        build_domain_event(
            verb=verb,
            project_id=project.id,
            tenant_id=project.tenant_id,
            asset_kind="entity",
            asset_id=uuid.uuid4(),
            emitted_at=emitted_at,
            payload={"entity_id": str(uuid.uuid4()), "secret": "never broadcast"},
        ),
    )


def test_cursor_round_trips_and_rejects_malformed_values() -> None:
    cursor = OperationalMapCursor(
        sequence=42,
    )

    assert OperationalMapCursor.decode(cursor.encode()) == cursor
    with pytest.raises(ValueError, match="invalid operational-map cursor"):
        OperationalMapCursor.decode("not-a-cursor")


def test_stream_is_forward_only_bounded_and_content_free(
    db_session: Session,
    project: Project,
) -> None:
    start = datetime(2026, 8, 11, 12, 0, tzinfo=timezone.utc)
    after = OperationalMapCursor(sequence=0)
    _event(
        db_session,
        project,
        verb="ontology.object.state_changed",
        emitted_at=start + timedelta(seconds=1),
    )
    _event(
        db_session,
        project,
        verb="realtime.connection.join",
        emitted_at=start + timedelta(seconds=2),
    )
    _event(
        db_session,
        project,
        verb="ontology.rule.fired",
        emitted_at=start + timedelta(seconds=3),
    )
    _event(
        db_session,
        project,
        verb="ontology.tabular.materialized",
        emitted_at=start + timedelta(seconds=4),
    )
    _event(
        db_session,
        project,
        verb="ontology.track.observations_appended",
        emitted_at=start + timedelta(seconds=5),
    )
    db_session.commit()

    first = list_operational_map_invalidations(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        project_branch_id=None,
        after=after,
        limit=2,
    )
    assert [row.topics for row in first] == [("states",), ("incidents",)]
    assert all(set(row.payload()) == {"cursor", "topics", "recorded_at"} for row in first)

    second = list_operational_map_invalidations(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        project_branch_id=None,
        after=first[-1].cursor,
        limit=2,
    )
    assert [row.topics for row in second] == [
        ("objects", "tracks", "states"),
        ("tracks", "objects"),
    ]
    assert (
        tail_operational_map_cursor(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            project_branch_id=None,
        )
        == second[-1].cursor
    )


def test_stream_never_crosses_project_scope(
    db_session: Session,
    project: Project,
) -> None:
    start = datetime(2026, 8, 11, 13, 0, tzinfo=timezone.utc)
    _event(
        db_session,
        project,
        verb="ontology.rule.fired",
        emitted_at=start,
    )
    db_session.commit()

    rows = list_operational_map_invalidations(
        db_session,
        project_id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_branch_id=None,
        after=OperationalMapCursor(sequence=0),
    )
    assert rows == []


def test_stream_cannot_observe_a_rolled_back_domain_event(
    db_session: Session,
    project: Project,
) -> None:
    _event(
        db_session,
        project,
        verb="ontology.object.state_changed",
        emitted_at=datetime(2026, 8, 11, 14, 0, tzinfo=timezone.utc),
    )
    db_session.rollback()

    rows = list_operational_map_invalidations(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        project_branch_id=None,
        after=OperationalMapCursor(sequence=0),
    )
    assert rows == []


def test_network_workspace_update_invalidates_saved_map_state(
    db_session: Session,
    project: Project,
) -> None:
    _event(
        db_session,
        project,
        verb="network_workspace.update",
        emitted_at=datetime(2026, 8, 11, 15, 0, tzinfo=timezone.utc),
    )
    db_session.commit()

    rows = list_operational_map_invalidations(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        project_branch_id=None,
        after=OperationalMapCursor(sequence=0),
    )
    assert [row.topics for row in rows] == [("workspace",)]


def test_spatial_coverage_event_invalidates_only_spatial_projection(
    db_session: Session,
    project: Project,
) -> None:
    _event(
        db_session,
        project,
        verb="ontology.spatial.coverage_observed",
        emitted_at=datetime(2026, 8, 11, 16, 0, tzinfo=timezone.utc),
    )
    db_session.commit()

    rows = list_operational_map_invalidations(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        project_branch_id=None,
        after=OperationalMapCursor(sequence=0),
    )

    assert [row.topics for row in rows] == [("spatial",)]
