"""Operational-state replay returns complete, access-governed history windows."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

import backend.api.network.geo_object_state_history as history_api
from backend.api.network.geo_temporal_contract import GEO_REPLAY_MAX_WINDOW
from backend.core.middleware.principal_context import AccessPrincipal
from backend.models.access.users import User
from backend.models.knowledge.ontology_operations import (
    OntologyObjectState,
    OntologyObjectStateTransition,
)
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.modules.permissions.role_lookup import role_id_for_key
from backend.tests.support.alert_seed_helpers import operational_facility_type
from backend.tests.support.geo_seed_helpers import facility_entity
from backend.tests.support.guest_access import define_dimension, grant_principal, restrict_entity

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

UTC = timezone.utc
PROJECT_ID = "aaaaaaaa-0000-4000-8000-000000000007"


def _transition(
    session: Session,
    project: Project,
    entity: Any,
    *,
    from_state: str | None,
    to_state: str,
    entered_at: datetime,
) -> None:
    session.add(
        OntologyObjectStateTransition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_id=entity.id,
            entity_type=entity.entity_type,
            from_state=from_state,
            to_state=to_state,
            entered_at=entered_at,
            actor_kind="system",
        )
    )


def _request(
    client: TestClient,
    project: Project,
    *,
    entity_ids: list[Any],
    start: datetime,
    end: datetime,
):
    return client.post(
        "/api/network/geo/object-state-history",
        json={
            "project_id": str(project.id),
            "entity_ids": [str(entity_id) for entity_id in entity_ids],
            "start": start.isoformat(),
            "end": end.isoformat(),
        },
    )


def test_history_returns_left_edge_baseline_and_complete_window(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    operational_facility_type(db_session, project)
    entity = facility_entity(db_session, project, "Line 4")
    t0 = datetime(2026, 8, 11, 10, tzinfo=UTC)
    t1 = t0 + timedelta(hours=1)
    t2 = t1 + timedelta(hours=1)
    _transition(
        db_session,
        project,
        entity,
        from_state=None,
        to_state="running",
        entered_at=t0,
    )
    _transition(
        db_session,
        project,
        entity,
        from_state="running",
        to_state="stuck",
        entered_at=t1,
    )
    _transition(
        db_session,
        project,
        entity,
        from_state="stuck",
        to_state="running",
        entered_at=t2,
    )
    db_session.add(
        OntologyObjectState(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_id=entity.id,
            entity_type="facility",
            state="running",
            previous_state="stuck",
            state_entered_at=t2,
        )
    )
    db_session.commit()

    response = _request(
        admin_client,
        project,
        entity_ids=[entity.id],
        start=t0 + timedelta(minutes=30),
        end=t1 + timedelta(minutes=30),
    )

    assert response.status_code == 200, response.text
    body = response.json()
    history = body["histories"][str(entity.id)]
    assert history["baseline"]["state"] == "running"
    assert [row["to_state"] for row in history["transitions"]] == ["stuck"]
    assert {row["state"] for row in body["catalog"]} == {"running", "stuck"}
    assert body["entity_ids"] == [str(entity.id)]


def test_pre_history_current_state_is_a_truthful_baseline(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    operational_facility_type(db_session, project)
    entity = facility_entity(db_session, project, "Legacy Line")
    entered_at = datetime(2026, 1, 1, tzinfo=UTC)
    db_session.add(
        OntologyObjectState(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_id=entity.id,
            entity_type="facility",
            state="stuck",
            state_entered_at=entered_at,
        )
    )
    db_session.commit()

    response = _request(
        admin_client,
        project,
        entity_ids=[entity.id],
        start=entered_at + timedelta(days=1),
        end=entered_at + timedelta(days=2),
    )

    assert response.status_code == 200, response.text
    assert response.json()["histories"][str(entity.id)]["baseline"]["state"] == "stuck"


def test_missing_state_row_uses_declared_initial_state_without_inventing_entry_time(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    operational_facility_type(db_session, project)
    entity = facility_entity(db_session, project, "Unignited Legacy Line")
    db_session.commit()
    start = datetime(2026, 8, 11, 10, tzinfo=UTC)

    response = _request(
        admin_client,
        project,
        entity_ids=[entity.id],
        start=start,
        end=start + timedelta(hours=1),
    )

    assert response.status_code == 200, response.text
    assert response.json()["histories"][str(entity.id)]["baseline"] == {
        "state": "running",
        "entered_at": None,
    }


def test_legacy_current_state_inside_window_is_replayed_at_entered_time(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    operational_facility_type(db_session, project)
    entity = facility_entity(db_session, project, "Legacy Dock")
    start = datetime(2026, 8, 11, 10, tzinfo=UTC)
    entered_at = start + timedelta(hours=1)
    db_session.add(
        OntologyObjectState(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_id=entity.id,
            entity_type="facility",
            state="stuck",
            state_entered_at=entered_at,
        )
    )
    db_session.commit()

    response = _request(
        admin_client,
        project,
        entity_ids=[entity.id],
        start=start,
        end=start + timedelta(hours=2),
    )

    assert response.status_code == 200, response.text
    history = response.json()["histories"][str(entity.id)]
    assert history["baseline"] is None
    assert history["transitions"] == [
        {
            "id": f"legacy-current:{entity.id}",
            "from_state": None,
            "to_state": "stuck",
            "entered_at": entered_at.isoformat(),
            "actor_kind": "migration",
            "operation_run_id": None,
        }
    ]


def test_unreadable_entities_are_absent_before_event_counts(
    user_client: TestClient,
    db_session: Session,
    project: Project,
    normal_user: User,
    admin_user: User,
) -> None:
    operational_facility_type(db_session, project)
    db_session.add(
        ProjectMember(
            project_id=project.id,
            user_id=normal_user.id,
            role_id=role_id_for_key(db_session, key="viewer", tenant_id=None),
            added_by=admin_user.id,
        )
    )
    denied = facility_entity(db_session, project, "Classified Line")
    visible = facility_entity(db_session, project, "Open Line")
    entered_at = datetime(2026, 8, 11, 10, tzinfo=UTC)
    for entity in (denied, visible):
        _transition(
            db_session,
            project,
            entity,
            from_state=None,
            to_state="running",
            entered_at=entered_at,
        )
    db_session.commit()
    defined = define_dimension(db_session, project, "clearance", ["classified"])
    denied_id, visible_id = denied.id, visible.id
    restrict_entity(db_session, defined, denied_id, "classified")
    db_session.commit()
    window = {
        "entity_ids": [denied_id, visible_id],
        "start": entered_at - timedelta(minutes=1),
        "end": entered_at + timedelta(minutes=1),
    }

    response = _request(user_client, project, **window)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["entity_ids"] == [str(visible_id)]
    assert set(body["histories"]) == {str(visible_id)}
    assert "withheld" not in response.text

    grant_principal(db_session, defined, AccessPrincipal("user", str(normal_user.id)), "classified")
    db_session.commit()
    entitled = _request(user_client, project, **window)
    assert entitled.status_code == 200, entitled.text
    assert set(entitled.json()["histories"]) == {str(denied_id), str(visible_id)}


def test_history_refuses_oversized_windows(
    admin_client: TestClient,
    project: Project,
) -> None:
    start = datetime(2025, 1, 1, tzinfo=UTC)
    response = _request(
        admin_client,
        project,
        entity_ids=[],
        start=start,
        end=start + GEO_REPLAY_MAX_WINDOW + timedelta(days=1),
    )
    assert response.status_code == 422
    assert "100 years" in response.text


def test_history_refuses_partial_event_sets(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    operational_facility_type(db_session, project)
    entity = facility_entity(db_session, project, "Busy Line")
    start = datetime(2026, 8, 11, 10, tzinfo=UTC)
    _transition(
        db_session,
        project,
        entity,
        from_state=None,
        to_state="running",
        entered_at=start + timedelta(minutes=1),
    )
    _transition(
        db_session,
        project,
        entity,
        from_state="running",
        to_state="stuck",
        entered_at=start + timedelta(minutes=2),
    )
    db_session.commit()
    monkeypatch.setattr(history_api, "GEO_STATE_HISTORY_EVENT_CAP", 1)

    response = _request(
        admin_client,
        project,
        entity_ids=[entity.id],
        start=start,
        end=start + timedelta(hours=1),
    )
    assert response.status_code == 422
    assert "narrow the time window or viewport" in response.text


def test_history_requires_project_access(client: TestClient, project: Project) -> None:
    now = datetime.now(UTC)
    response = _request(
        client,
        project,
        entity_ids=[],
        start=now - timedelta(hours=1),
        end=now,
    )
    assert response.status_code in {401, 403}
