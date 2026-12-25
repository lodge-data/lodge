"""Alerts on the map: what the project noticed, and what it could not draw.

Four properties are pinned, and three of them are about NOT LYING rather than
about returning rows:

- An alert on an entity with no coordinate is never dropped. It arrives in
  ``off_map`` with the reason, because a firing that silently does not appear
  leaves an operator reading a calm map as "nothing happened".
- An alert on an entity the caller may not read is absent from
  ``alerts``, from ``off_map`` AND from ``total``. There is no withheld count,
  because a count of hidden alerts is a bit about hidden facilities.
- The cap keeps the rows that MATTER, not the newest. A critical alert older
  than five hundred warnings still arrives.
- The severity a response carries is the escalated one, so a firing that could
  not act reads critical however relaxed its author was.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.api.network.geo_alerts import GEO_ALERT_CAP
from backend.api.network.geo_temporal_contract import GEO_REPLAY_MAX_WINDOW
from backend.core.middleware.principal_context import AccessPrincipal
from backend.models.access.users import User
from backend.models.knowledge.entity_geo_positions import (
    PLACEMENT_REASON_NON_NUMERIC,
    PLACEMENT_STATUS_UNPARSED,
)
from backend.models.knowledge.operational_rules import OperationalRuleFiring
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.modules.permissions.role_lookup import role_id_for_key
from backend.tests.support.alert_seed_helpers import (
    alert_rule,
    operation_run,
    operation_type,
    operational_facility_type,
    rule_firing,
)
from backend.tests.support.geo_seed_helpers import (
    facility_entity,
    place_facility,
    unplaced_geo_position,
)
from backend.tests.support.guest_access import define_dimension, grant_principal, restrict_entity

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

_HUNTSVILLE = (-86.58, 34.73)


def _alerts(client: TestClient, project: Project) -> dict[str, Any]:
    response = client.get(f"/api/network/geo/alerts?project_id={project.id}")
    assert response.status_code == 200, response.text
    return response.json()


def _alerts_in_window(
    client: TestClient,
    project: Project,
    *,
    start: datetime,
    end: datetime,
) -> dict[str, Any]:
    response = client.get(
        "/api/network/geo/alerts",
        params={
            "project_id": str(project.id),
            "start": start.isoformat(),
            "end": end.isoformat(),
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


@pytest.fixture
def alerting(db_session: Session, project: Project) -> dict[str, Any]:
    """One operational, placeable type and one action it can propose."""

    operational_facility_type(db_session, project)
    action = operation_type(db_session, project, allowed_source_states=["stuck"])
    rule = alert_rule(db_session, project, operation_type_id=action.id)
    db_session.commit()
    return {"action": action, "rule": rule}


def _fire(
    session: Session,
    project: Project,
    alerting: dict[str, Any],
    *,
    entity_id: Any,
    occurrence_key: str,
    status: str = "succeeded",
    error: str | None = None,
    run_status: str | None = None,
) -> None:
    run_id = None
    if run_status is not None and entity_id is not None:
        run_id = operation_run(
            session,
            project,
            operation_type_id=alerting["action"].id,
            target_entity_id=entity_id,
            status=run_status,
        ).id
    rule_firing(
        session,
        project,
        rule_id=alerting["rule"].id,
        entity_id=entity_id,
        occurrence_key=occurrence_key,
        status=status,
        error=error,
        operation_run_id=run_id,
    )


class TestOnTheMap:
    def test_a_placed_alert_carries_its_coordinates_rule_and_run(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        alerting: dict[str, Any],
    ) -> None:
        lon, lat = _HUNTSVILLE
        entity = place_facility(db_session, project, "Huntsville Plant", lon=lon, lat=lat)
        _fire(
            db_session,
            project,
            alerting,
            entity_id=entity.id,
            occurrence_key="dwell:one",
            run_status="pending_approval",
        )
        db_session.commit()

        body = _alerts(admin_client, project)
        assert body["off_map"] == []
        assert len(body["alerts"]) == 1
        alert = body["alerts"][0]
        assert alert["longitude"] == pytest.approx(lon)
        assert alert["latitude"] == pytest.approx(lat)
        assert alert["rule_name"] == "restart when stuck"
        assert alert["entity_name"] == "Huntsville Plant"
        assert alert["run_status"] == "pending_approval"
        assert body["total"] == 1
        assert body["truncated"] is False

    def test_a_failed_firing_reads_critical_however_relaxed_its_author_was(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        alerting: dict[str, Any],
    ) -> None:
        alerting["rule"].severity = "info"
        db_session.add(alerting["rule"])
        lon, lat = _HUNTSVILLE
        entity = place_facility(db_session, project, "Huntsville Plant", lon=lon, lat=lat)
        _fire(
            db_session,
            project,
            alerting,
            entity_id=entity.id,
            occurrence_key="dwell:one",
            status="failed",
            error="the adapter refused",
        )
        db_session.commit()

        alert = _alerts(admin_client, project)["alerts"][0]
        assert alert["severity"] == "critical"
        assert alert["error"] == "the adapter refused"
        # No run was ever created, and that is not an error state to hide.
        assert alert["run_status"] is None

    def test_replay_window_returns_only_incidents_detected_inside_it(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        alerting: dict[str, Any],
    ) -> None:
        entity = place_facility(
            db_session,
            project,
            "Huntsville Plant",
            lon=_HUNTSVILLE[0],
            lat=_HUNTSVILLE[1],
        )
        start = datetime(2026, 8, 11, 10, tzinfo=timezone.utc)
        _fire(
            db_session,
            project,
            alerting,
            entity_id=entity.id,
            occurrence_key="before",
        )
        before = db_session.exec(
            select(OperationalRuleFiring).where(OperationalRuleFiring.occurrence_key == "before")
        ).one()
        before.created_at = start - timedelta(minutes=1)
        _fire(
            db_session,
            project,
            alerting,
            entity_id=entity.id,
            occurrence_key="inside",
        )
        inside = db_session.exec(
            select(OperationalRuleFiring).where(OperationalRuleFiring.occurrence_key == "inside")
        ).one()
        inside.created_at = start + timedelta(minutes=1)
        db_session.add(before)
        db_session.add(inside)
        db_session.commit()

        body = _alerts_in_window(
            admin_client,
            project,
            start=start,
            end=start + timedelta(minutes=2),
        )
        assert [row["id"] for row in body["alerts"]] == [str(inside.id)]

    def test_replay_window_is_bounded(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        start = datetime(2025, 1, 1, tzinfo=timezone.utc)
        response = admin_client.get(
            "/api/network/geo/alerts",
            params={
                "project_id": str(project.id),
                "start": start.isoformat(),
                "end": (start + GEO_REPLAY_MAX_WINDOW + timedelta(days=1)).isoformat(),
            },
        )
        assert response.status_code == 422
        assert "100 years" in response.text


class TestOffTheMap:
    def test_an_unplaceable_entity_keeps_its_alert_with_the_reason(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        alerting: dict[str, Any],
    ) -> None:
        entity = facility_entity(db_session, project, "Bad Coordinates Plant")
        db_session.add(
            unplaced_geo_position(
                project,
                entity,
                placement_status=PLACEMENT_STATUS_UNPARSED,
                placement_reason=PLACEMENT_REASON_NON_NUMERIC,
            )
        )
        _fire(db_session, project, alerting, entity_id=entity.id, occurrence_key="dwell:one")
        db_session.commit()

        body = _alerts(admin_client, project)
        assert body["alerts"] == []
        assert [row["reason"] for row in body["off_map"]] == ["unplaceable"]
        assert body["off_map"][0]["entity_name"] == "Bad Coordinates Plant"
        # Off-map rows are alerts, so they are counted like alerts.
        assert body["total"] == 1

    def test_an_entity_with_no_placement_row_keeps_its_alert(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        alerting: dict[str, Any],
    ) -> None:
        entity = facility_entity(db_session, project, "Never Resolved Plant")
        _fire(db_session, project, alerting, entity_id=entity.id, occurrence_key="dwell:one")
        db_session.commit()

        body = _alerts(admin_client, project)
        assert [row["reason"] for row in body["off_map"]] == ["no_placement"]

    def test_a_project_level_firing_with_no_entity_keeps_its_alert(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        alerting: dict[str, Any],
    ) -> None:
        """What a scheduled rule with no target writes. An inner join to
        ``entities`` would delete it and nobody would ever know."""

        _fire(db_session, project, alerting, entity_id=None, occurrence_key="sched:one")
        db_session.commit()

        body = _alerts(admin_client, project)
        assert len(body["off_map"]) == 1
        assert body["off_map"][0]["reason"] == "no_placement"
        assert body["off_map"][0]["entity_id"] is None


def _viewer_member(session: Session, project: Project, user: User, added_by: User) -> None:
    session.add(
        ProjectMember(
            project_id=project.id,
            user_id=user.id,
            role_id=role_id_for_key(session, key="viewer", tenant_id=None),
            added_by=added_by.id,
        )
    )


class TestAccess:
    def _classified_and_open(
        self, session: Session, project: Project, alerting: dict[str, Any]
    ) -> Any:
        lon, lat = _HUNTSVILLE
        classified = place_facility(session, project, "Classified Plant", lon=lon, lat=lat)
        open_plant = place_facility(session, project, "Open Plant", lon=lon + 0.5, lat=lat)
        _fire(session, project, alerting, entity_id=classified.id, occurrence_key="dwell:one")
        _fire(session, project, alerting, entity_id=open_plant.id, occurrence_key="dwell:two")
        session.commit()
        defined = define_dimension(session, project, "clearance", ["classified"])
        restrict_entity(session, defined, classified.id, "classified")
        session.commit()
        return defined

    def test_a_denied_entity_is_absent_from_every_figure(
        self,
        user_client: TestClient,
        db_session: Session,
        project: Project,
        normal_user: User,
        admin_user: User,
        alerting: dict[str, Any],
    ) -> None:
        """Not marked withheld, not counted separately. The response a viewer
        gets is the response they would have got had the facility never
        existed."""

        _viewer_member(db_session, project, normal_user, admin_user)
        self._classified_and_open(db_session, project, alerting)

        body = _alerts(user_client, project)
        assert [row["entity_name"] for row in body["alerts"]] == ["Open Plant"]
        assert body["off_map"] == []
        # The count too, not only the rows.
        assert body["total"] == 1
        assert "withheld" not in str(body)
        assert "Classified" not in str(body)

    def test_an_entitled_caller_sees_the_same_alert(
        self,
        user_client: TestClient,
        db_session: Session,
        project: Project,
        normal_user: User,
        admin_user: User,
        alerting: dict[str, Any],
    ) -> None:
        """A restricted entity is a gate, not a delete: a caller holding the
        key sees its alert and it counts."""

        _viewer_member(db_session, project, normal_user, admin_user)
        defined = self._classified_and_open(db_session, project, alerting)
        grant_principal(
            db_session, defined, AccessPrincipal("user", str(normal_user.id)), "classified"
        )
        db_session.commit()

        body = _alerts(user_client, project)
        assert sorted(row["entity_name"] for row in body["alerts"]) == [
            "Classified Plant",
            "Open Plant",
        ]
        assert body["total"] == 2


class TestTheCap:
    def test_the_cap_keeps_the_severe_rows_not_the_newest(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        alerting: dict[str, Any],
    ) -> None:
        """The reason the query orders by effective severity at all.

        The critical firing is written FIRST, so under a recency-only order it
        is the one row past the cap -- and a response that then labels its
        contents "warning" while an unshown critical exists is the failure this
        surface cannot have.
        """

        lon, lat = _HUNTSVILLE
        entity = place_facility(db_session, project, "Huntsville Plant", lon=lon, lat=lat)
        _fire(
            db_session,
            project,
            alerting,
            entity_id=entity.id,
            occurrence_key="dwell:critical",
            status="failed",
            error="the adapter refused",
        )
        for index in range(GEO_ALERT_CAP + 1):
            _fire(
                db_session,
                project,
                alerting,
                entity_id=entity.id,
                occurrence_key=f"dwell:{index}",
            )
        db_session.commit()

        body = _alerts(admin_client, project)
        assert len(body["alerts"]) + len(body["off_map"]) == GEO_ALERT_CAP
        assert body["total"] == GEO_ALERT_CAP + 2
        assert body["truncated"] is True
        assert body["alerts"][0]["severity"] == "critical"
        assert body["alerts"][0]["error"] == "the adapter refused"


class TestWhatIsNotAnAlert:
    def test_a_retired_rule_s_firings_are_history_not_attention(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        alerting: dict[str, Any],
    ) -> None:
        from datetime import datetime, timezone

        lon, lat = _HUNTSVILLE
        entity = place_facility(db_session, project, "Huntsville Plant", lon=lon, lat=lat)
        _fire(db_session, project, alerting, entity_id=entity.id, occurrence_key="dwell:one")
        alerting["rule"].archived_at = datetime.now(timezone.utc)
        db_session.add(alerting["rule"])
        db_session.commit()

        body = _alerts(admin_client, project)
        assert body["alerts"] == []
        assert body["off_map"] == []
        assert body["total"] == 0


def test_alerts_require_project_access(client: TestClient, project: Project) -> None:
    response = client.get(f"/api/network/geo/alerts?project_id={project.id}")
    assert response.status_code in {401, 403}, response.text
