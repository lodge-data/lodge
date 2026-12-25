"""Map reads admit records through canonical access, signed in and in public apps.

Each read is checked three ways: a record the caller may not read is absent
before any figure is taken, the same record appears once the caller holds its
key, and a record restricted only against public release (``embed``) is left
out of the published app's read while the signed-in route still returns it.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.geo_space_time_searches import GeoSpaceTimeSearchRun
from backend.models.knowledge.ontology_operations import OntologyObjectState
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.modules.permissions.role_lookup import role_id_for_key
from backend.tests.support.alert_seed_helpers import (
    alert_rule,
    operation_type,
    operational_facility_type,
    rule_firing,
)
from backend.tests.api.modeling.test_public_app_serving import _app_workspace, _publish
from backend.tests.support.geo_seed_helpers import facility_entity, place_facility
from backend.tests.support.guest_access import (
    AthleteKeys,
    define_dimension,
    grant_principal,
    restrict_entity,
    restrict_operation,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

UTC = timezone.utc
_WINDOW_START = datetime(2026, 8, 11, 10, tzinfo=UTC)
_WINDOW_END = _WINDOW_START + timedelta(hours=1)


def _viewer(session: Session, project: Project, user: User) -> None:
    session.add(
        ProjectMember(
            project_id=project.id,
            user_id=user.id,
            role_id=role_id_for_key(session, key="viewer", tenant_id=None),
        )
    )
    session.commit()


def _restricted(session: Session, project: Project, entity: Entity) -> AthleteKeys:
    if entity in session:
        session.refresh(entity)
        session.expunge(entity)
    defined = define_dimension(session, project, "clearance", ["classified"])
    restrict_entity(session, defined, entity.id, "classified")
    session.commit()
    return defined


def _grant(session: Session, defined: AthleteKeys, user: User) -> None:
    grant_principal(session, defined, AccessPrincipal("user", str(user.id)), "classified")
    session.commit()


def _embed_only(session: Session, project: Project, entity: Entity) -> None:
    defined = define_dimension(session, project, "release", ["public"])
    restrict_operation(session, defined, "entity", entity.id, "embed", "public")
    session.commit()


def _state(session: Session, project: Project, entity: Entity, state: str) -> None:
    session.add(
        OntologyObjectState(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_id=entity.id,
            entity_type=entity.entity_type,
            state=state,
        )
    )


def _object_states(client: TestClient, url: str, project: Project, *ids: uuid.UUID) -> Any:
    response = client.post(
        url, json={"project_id": str(project.id), "entity_ids": [str(value) for value in ids]}
    )
    assert response.status_code == 200, response.text
    return response.json()


def _tracks(client: TestClient, url: str, project: Project, *ids: uuid.UUID) -> Any:
    response = client.post(
        url,
        json={
            "project_id": str(project.id),
            "entity_ids": [str(value) for value in ids],
            "start": _WINDOW_START.isoformat(),
            "end": _WINDOW_END.isoformat(),
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def _legend_total(body: dict[str, Any]) -> int:
    return sum(row["count"] for row in body["legend"])


def _operational_pair(session: Session, project: Project) -> tuple[Entity, Entity]:
    operational_facility_type(session, project)
    hidden = facility_entity(session, project, "Classified Line")
    visible = facility_entity(session, project, "Open Line")
    _state(session, project, hidden, "running")
    _state(session, project, visible, "running")
    session.commit()
    session.refresh(hidden)
    session.refresh(visible)
    session.expunge(hidden)
    session.expunge(visible)
    return hidden, visible


def test_object_states_leave_out_unreadable_entities_before_the_legend_is_counted(
    user_client: TestClient, db_session: Session, project: Project, normal_user: User
) -> None:
    _viewer(db_session, project, normal_user)
    hidden, visible = _operational_pair(db_session, project)
    stateless = facility_entity(db_session, project, "Hidden Stateless")
    db_session.commit()
    db_session.refresh(stateless)
    db_session.expunge(stateless)
    defined = _restricted(db_session, project, hidden)
    restrict_entity(db_session, defined, stateless.id, "classified")
    db_session.commit()
    url = "/api/network/geo/object-states"

    body = _object_states(user_client, url, project, hidden.id, visible.id, stateless.id)
    assert set(body["states"]) == {str(visible.id)}
    assert _legend_total(body) == 1
    assert body["stateless_count"] == 0
    assert "Classified" not in str(body)

    _grant(db_session, defined, normal_user)
    entitled = _object_states(user_client, url, project, hidden.id, visible.id, stateless.id)
    assert set(entitled["states"]) == {str(hidden.id), str(visible.id)}
    assert _legend_total(entitled) == 2
    assert entitled["stateless_count"] == 1


def test_tracks_leave_out_unreadable_entities(
    user_client: TestClient, db_session: Session, project: Project, normal_user: User
) -> None:
    _viewer(db_session, project, normal_user)
    hidden = facility_entity(db_session, project, "Classified Vessel")
    visible = facility_entity(db_session, project, "Open Vessel")
    db_session.commit()
    defined = _restricted(db_session, project, hidden)
    url = "/api/network/geo/tracks"

    body = _tracks(user_client, url, project, hidden.id, visible.id)
    assert body["entity_ids"] == [str(visible.id)]
    assert str(hidden.id) not in str(body)

    _grant(db_session, defined, normal_user)
    entitled = _tracks(user_client, url, project, hidden.id, visible.id)
    assert set(entitled["entity_ids"]) == {str(hidden.id), str(visible.id)}


def test_a_saved_space_time_search_returns_only_entities_readable_now(
    user_client: TestClient,
    db_session: Session,
    project: Project,
    normal_user: User,
    admin_user: User,
) -> None:
    _viewer(db_session, project, normal_user)
    hidden = facility_entity(db_session, project, "Classified Vessel")
    visible = facility_entity(db_session, project, "Open Vessel")
    run = GeoSpaceTimeSearchRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        created_by=admin_user.id,
        request={
            "polygon": {"type": "Polygon", "coordinates": []},
            "start": _WINDOW_START.isoformat(),
            "end": _WINDOW_END.isoformat(),
            "granularity": "raw",
        },
        status="succeeded",
        progress={"stage": "complete", "completed": 2, "total": 2},
        candidate_entity_ids=[str(hidden.id), str(visible.id)],
        results=[
            {"entity_id": str(entity.id), "entity_name": entity.canonical_name, "intervals": []}
            for entity in (hidden, visible)
        ],
    )
    db_session.add(run)
    db_session.commit()
    defined = _restricted(db_session, project, hidden)
    url = f"/api/network/geo/space-time-search/{run.id}"

    response = user_client.get(url)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["entity_ids"] == [str(visible.id)]
    assert (body["count"], body["searched"]) == (1, 1)
    assert "Classified Vessel" not in response.text

    _grant(db_session, defined, normal_user)
    entitled = user_client.get(url).json()
    assert set(entitled["entity_ids"]) == {str(hidden.id), str(visible.id)}
    assert (entitled["count"], entitled["searched"]) == (2, 2)


def _token(publisher: TestClient, project: Project) -> str:
    return _publish(publisher, _app_workspace(publisher, project))["token"]


def test_embed_restriction_hides_object_states_and_tracks_only_from_the_public_app(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    unreleased, released = _operational_pair(db_session, project)
    _embed_only(db_session, project, unreleased)
    token = _token(publisher, project)
    base = f"/api/public-apps/{token}/network/geo"
    ids = (unreleased.id, released.id)

    public_states = _object_states(visitor, f"{base}/object-states", project, *ids)
    assert set(public_states["states"]) == {str(released.id)}
    assert _legend_total(public_states) == 1
    member_states = _object_states(publisher, "/api/network/geo/object-states", project, *ids)
    assert set(member_states["states"]) == {str(unreleased.id), str(released.id)}

    public_tracks = _tracks(visitor, f"{base}/tracks", project, *ids)
    assert public_tracks["entity_ids"] == [str(released.id)]
    member_tracks = _tracks(publisher, "/api/network/geo/tracks", project, *ids)
    assert set(member_tracks["entity_ids"]) == {str(unreleased.id), str(released.id)}


def test_embed_restriction_hides_alerts_and_their_count_only_from_the_public_app(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    operational_facility_type(db_session, project)
    action = operation_type(db_session, project, allowed_source_states=["stuck"])
    rule = alert_rule(db_session, project, operation_type_id=action.id)
    unreleased = place_facility(db_session, project, "Unreleased Plant", lon=-86.5, lat=34.7)
    released = place_facility(db_session, project, "Released Plant", lon=-86.0, lat=34.7)
    for entity in (unreleased, released):
        rule_firing(
            db_session,
            project,
            rule_id=rule.id,
            entity_id=entity.id,
            occurrence_key=f"dwell:{entity.id}",
        )
    db_session.commit()
    _embed_only(db_session, project, unreleased)
    token = _token(publisher, project)

    public = visitor.get(f"/api/public-apps/{token}/network/geo/alerts")
    assert public.status_code == 200, public.text
    assert [row["entity_name"] for row in public.json()["alerts"]] == ["Released Plant"]
    assert public.json()["total"] == 1
    assert "Unreleased" not in public.text

    member = publisher.get("/api/network/geo/alerts", params={"project_id": str(project.id)})
    assert member.status_code == 200, member.text
    assert {row["entity_name"] for row in member.json()["alerts"]} == {
        "Unreleased Plant",
        "Released Plant",
    }
    assert member.json()["total"] == 2
