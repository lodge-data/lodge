"""``POST /geo/geofences``: the route that turns a ring into an object.

Two things are pinned here that no unit test can pin. First, the ROLE ladder:
this route creates a durable object other people's automation will fire on, so
it takes an editor even though a viewer may draw the identical lasso through
region-select. Second, that the fence it creates is immediately answerable by
region-select -- which is the entire justification for making a geofence an
entity instead of a bespoke table, and would fail silently if the placement
were not written in the same transaction.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, col, select

from backend.models.knowledge.entities import Entity
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.modules.ontology.geo.geofences import GEOFENCE_ENTITY_TYPE
from backend.modules.permissions.role_lookup import role_id_for_key

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

# A square around Huntsville, Alabama, matching the region-select tests.
_YARD = {
    "type": "Polygon",
    "coordinates": [
        [
            [-87.0, 34.0],
            [-86.0, 34.0],
            [-86.0, 35.0],
            [-87.0, 35.0],
            [-87.0, 34.0],
        ]
    ],
}


def _create(
    client: TestClient,
    project: Project,
    *,
    name: str = "Yard A",
    boundary: dict | None = None,
    zone_kind: str = "inclusion",
):
    return client.post(
        "/api/network/geo/geofences",
        json={
            "project_id": str(project.id),
            "name": name,
            "boundary": boundary if boundary is not None else _YARD,
            "zone_kind": zone_kind,
        },
    )


def test_a_created_fence_is_immediately_selectable_as_a_region(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    """The whole argument for entities over a bespoke ``geofences`` table.

    A fence placed through the ordinary placement writer answers the ordinary
    region probe with no new code. If the placement were written outside the
    creating transaction -- or not at all -- this route would still return 200
    and the fence would be invisible to every geographic surface including its
    own sweep.
    """

    response = _create(admin_client, project)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["entity_type"] == GEOFENCE_ENTITY_TYPE
    assert body["zone_kind"] == "inclusion"
    assert body["polygon_repaired"] is False

    selected = admin_client.post(
        "/api/network/geo/region-select",
        json={"project_id": str(project.id), "polygon": _YARD},
    )
    assert selected.status_code == 200, selected.text
    assert selected.json()["entity_ids"] == [body["geofence_id"]]
    assert selected.json()["by_type"] == {GEOFENCE_ENTITY_TYPE: 1}


def test_a_viewer_may_draw_a_lasso_but_may_not_mint_a_fence(
    user_client: TestClient,
    db_session: Session,
    project: Project,
    normal_user,
) -> None:
    """The role split is the point, so both halves are asserted together.

    A viewer refused BOTH calls would prove nothing about this route; what
    matters is that the same person who can freely ask "what is in here" cannot
    create the object that makes other people's rules fire.
    """

    db_session.add(
        ProjectMember(
            project_id=project.id,
            user_id=normal_user.id,
            role_id=role_id_for_key(db_session, key="viewer", tenant_id=None),
        )
    )
    db_session.commit()

    lasso = user_client.post(
        "/api/network/geo/region-select",
        json={"project_id": str(project.id), "polygon": _YARD},
    )
    assert lasso.status_code == 200, lasso.text

    refused = _create(user_client, project)
    # 404, not 403, and deliberately: ``verify_project_role`` refuses by
    # denying the project's existence rather than confirming it and denying the
    # act, so an unauthorized caller cannot enumerate projects by probing.
    assert refused.status_code == 404, refused.text
    assert (
        db_session.exec(select(Entity).where(col(Entity.entity_type) == GEOFENCE_ENTITY_TYPE)).all()
        == []
    )


def test_an_unknown_zone_kind_is_a_422_and_writes_nothing(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    response = _create(admin_client, project, zone_kind="perimeter")
    assert response.status_code == 422, response.text
    assert (
        db_session.exec(select(Entity).where(col(Entity.entity_type) == GEOFENCE_ENTITY_TYPE)).all()
        == []
    )


def test_a_ring_that_cannot_be_repaired_is_refused_before_anything_is_written(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    """The shared decoder's refusal reaches the caller as a 422, not a 500.

    A zero-area ring degrades to a line under ``make_valid``, which is not a
    region anybody drew. Accepting it would mint a fence that can never contain
    anything, whose rules would read as merely quiet.
    """

    response = _create(
        admin_client,
        project,
        boundary={
            "type": "Polygon",
            "coordinates": [[[-87.0, 34.0], [-86.0, 35.0], [-85.0, 36.0], [-87.0, 34.0]]],
        },
    )
    assert response.status_code == 422, response.text
    assert (
        db_session.exec(select(Entity).where(col(Entity.entity_type) == GEOFENCE_ENTITY_TYPE)).all()
        == []
    )
