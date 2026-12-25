"""The geographic window's ``has_more_nodes`` flag, as an attack surface.

Every coordinate and every count in these responses is correctly filtered. The
disclosure this file pins closed came from neither: it came from a BOOLEAN that
paired two figures which are each defensible alone.

``projection.geo_node_count`` is a project-wide, pre-policy total, and a
project-wide total carries no bounding box, so no number of requests turns it
into a position -- the response publishes it outright as
``meta.geo_placement.placed_nodes``. The returned row count is honestly bounded
by the caller's own node budget. Compared with each other they are a coordinate.
Set ``max_nodes`` above the placed total the response just published and
``has_more_nodes`` reduces to "this box misses at least one placed node,
counting the ones you may not see"; bisect the box's western edge on that one
bit and a classified facility's longitude falls out to float precision in forty
requests.

So the tests below assert the bit does not move. A viewer's flag has to answer
one question -- "does this box hold more nodes I MAY SEE than the budget
returned" -- and that question is asked of the same population the payload was
drawn from, at the select that drew it. The tile variant is asserted too: it is
what the pane actually streams on pan and zoom, and it carried the identical
comparison.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, col, update

from backend.core.middleware.principal_context import AccessPrincipal
from backend.core.network.projections import materialize_network_graph_projection
from backend.models.access.users import User
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.models.workspaces.network_graph_projections import (
    NetworkGraphProjection,
    NetworkGraphProjectionNode,
)
from backend.modules.permissions.role_lookup import role_id_for_key
from backend.tests.support.geo_seed_helpers import LAT_LON_BINDING, place_facility
from backend.tests.support.guest_access import (
    AthleteKeys,
    define_dimension,
    grant_principal,
    restrict_entity,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

# The facilities an ordinary viewer may see, clustered in northern Alabama.
# Twelve of them, because the route's node budget floors at ten and the flag
# also has to be shown still reporting a genuinely truncated viewport.
_VISIBLE_COUNT = 12
_VISIBLE = {
    f"Alabama Plant {index}": (-87.0 + index * 0.08, 34.60) for index in range(_VISIBLE_COUNT)
}
# And one they must not learn exists, well to the west of them so that a box
# whose eastern edge holds the cluster can be walked west across it.
_SECRET_LON = -119.2734
_SECRET_LAT = 36.4102

# Every probe box shares three edges and moves only its western one, so the one
# variable in the experiment is "is the classified facility inside".
_EAST = -80.0
_SOUTH = 20.0
_NORTH = 50.0

# Above every placed node the project holds, so the budget can never be the
# reason a flag is true. This is the request the attack makes, and the response
# publishes the total that tells the attacker to make it.
_BUDGET_ABOVE_EVERYTHING = 1000

# Exactly the viewer's own population. The interesting budget: for them the box
# is fully drawn on both sides of the classified facility, while for an admin
# the same budget truncates the box that encloses it.
_BUDGET_AT_THE_VIEWERS_POPULATION = _VISIBLE_COUNT


@pytest.fixture(autouse=True)
def _facility_binding(facility_geo_binding) -> None:
    facility_geo_binding(LAT_LON_BINDING)


def _seed(session: Session, project: Project) -> tuple[uuid.UUID, AthleteKeys]:
    """Place the open facilities and the restricted one, and project them."""

    positions: dict[uuid.UUID, tuple[float, float]] = {}
    for name, (lon, lat) in _VISIBLE.items():
        entity = place_facility(session, project, name, lon=lon, lat=lat)
        positions[entity.id] = (lon, lat)
    secret = place_facility(
        session,
        project,
        "Classified Plant",
        lon=_SECRET_LON,
        lat=_SECRET_LAT,
    )
    positions[secret.id] = (_SECRET_LON, _SECRET_LAT)
    session.commit()

    projection = materialize_network_graph_projection(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    session.commit()
    # Stand in for the placement pass: geo_x/geo_y/geo_lod_rank are written
    # together, which is the invariant every geographic select relies on.
    for rank, (entity_id, (lon, lat)) in enumerate(positions.items()):
        session.execute(
            update(NetworkGraphProjectionNode)
            .where(col(NetworkGraphProjectionNode.projection_id) == projection.id)
            .where(col(NetworkGraphProjectionNode.entity_id) == entity_id)
            .values(geo_x=lon, geo_y=lat, geo_lod_rank=rank)
        )
    session.execute(
        update(NetworkGraphProjection)
        .where(col(NetworkGraphProjection.id) == projection.id)
        .values(
            geo_node_count=len(positions),
            geo_unplaceable_count=0,
            geo_placement_signature="placement-signature-1",
        )
    )
    session.commit()
    secret_id = secret.id
    defined = define_dimension(session, project, "clearance", ["secret"])
    restrict_entity(session, defined, secret_id, "secret")
    session.commit()
    return secret_id, defined


def _join_as_viewer(session: Session, project: Project, user: User, admin: User) -> None:
    session.add(
        ProjectMember(
            project_id=project.id,
            user_id=user.id,
            role_id=role_id_for_key(session, key="viewer", tenant_id=None),
            added_by=admin.id,
        )
    )
    session.commit()


def _probe(
    client: TestClient,
    project: Project,
    *,
    west: float,
    max_nodes: int = _BUDGET_ABOVE_EVERYTHING,
    tile: bool = False,
) -> dict:
    params: dict[str, object] = {
        "project_id": str(project.id),
        "space": "lnglat",
        "min_x": west,
        "min_y": _SOUTH,
        "max_x": _EAST,
        "max_y": _NORTH,
        "max_nodes": max_nodes,
    }
    if tile:
        params["tile"] = "true"
    response = client.get("/api/network/graph", params=params)
    assert response.status_code == 200, response.text
    return response.json()


# The bisection the attack runs, as edges: one box enclosing the classified
# facility, one stopping just east of it, and a spread of edges in between that
# a binary search would visit. Every one of them must answer the same.
_WESTERN_EDGES = (-180.0, -160.0, -130.0, -119.28, -119.2734, -119.27, -100.0, -87.5)


def test_the_window_flag_does_not_move_with_the_box_around_a_classified_facility(
    user_client: TestClient,
    db_session: Session,
    project: Project,
    normal_user: User,
    admin_user: User,
) -> None:
    _join_as_viewer(db_session, project, normal_user, admin_user)
    secret_id, _defined = _seed(db_session, project)

    world = _probe(user_client, project, west=-180.0)
    # REVERSED, deliberately. This used to assert the viewer is told the project
    # holds thirteen placed facilities while being shown twelve, on the reasoning
    # that a project-wide total carries no bounding box and so cannot be turned
    # into a position. That reasoning still holds for POSITION, which is what this
    # file is about, and gating the figure does not weaken it.
    #
    # What changed is the company it keeps. ``total_entities`` in this same ``meta``
    # is now gated, and a raw project-wide total beside a gated one is a
    # subtraction: their difference is the denied count exactly. Two figures that
    # were each defensible alone stopped being defensible together -- which is the
    # same shape as the ``has_more_nodes`` disclosure this file exists for, one
    # level up.
    assert world["meta"]["geo_placement"]["placed_nodes"] == _VISIBLE_COUNT
    assert world["meta"]["returned_nodes"] == _VISIBLE_COUNT
    assert world["meta"]["in_bbox_placed_count"] == _VISIBLE_COUNT
    assert str(secret_id) not in {node["id"] for node in world["nodes"]}

    for budget in (_BUDGET_ABOVE_EVERYTHING, _BUDGET_AT_THE_VIEWERS_POPULATION):
        answers = {
            west: _probe(user_client, project, west=west, max_nodes=budget)["meta"]["graph_window"][
                "has_more_nodes"
            ]
            for west in _WESTERN_EDGES
        }
        assert set(answers.values()) == {False}, (budget, answers)

    # Nor does anything else in the response move: the node list, the in-view
    # count and the type breakdown are the same on both sides of the facility.
    encloses = _probe(user_client, project, west=-180.0)["meta"]
    misses = _probe(user_client, project, west=-87.5)["meta"]
    assert encloses["returned_nodes"] == misses["returned_nodes"] == _VISIBLE_COUNT
    assert encloses["in_bbox_placed_count"] == misses["in_bbox_placed_count"] == _VISIBLE_COUNT
    assert encloses["type_counts"] == misses["type_counts"]


def test_the_tile_flag_does_not_move_either(
    user_client: TestClient,
    db_session: Session,
    project: Project,
    normal_user: User,
    admin_user: User,
) -> None:
    """The same bit through ``tile=true``, which is what the pane streams."""

    _join_as_viewer(db_session, project, normal_user, admin_user)
    secret_id, _defined = _seed(db_session, project)

    for budget in (_BUDGET_ABOVE_EVERYTHING, _BUDGET_AT_THE_VIEWERS_POPULATION):
        answers = {
            west: _probe(user_client, project, west=west, max_nodes=budget, tile=True)["meta"][
                "graph_window"
            ]["has_more_nodes"]
            for west in _WESTERN_EDGES
        }
        assert set(answers.values()) == {False}, (budget, answers)

    tile = _probe(user_client, project, west=-180.0, tile=True)
    assert str(secret_id) not in {node[0] for node in tile["nodes"]}
    assert tile["meta"]["in_bbox_placed_count"] == _VISIBLE_COUNT


def test_the_flag_still_reports_a_truncated_viewport(
    user_client: TestClient,
    db_session: Session,
    project: Project,
    normal_user: User,
    admin_user: User,
) -> None:
    """Closed, not disabled.

    A flag that is always false would pass the two tests above and would also
    tell an analyst that a sampled map is a complete one, which is the failure
    the field exists to prevent. Below the viewer's own population the box no
    longer fits, and the flag says so -- in both surfaces, with the in-view
    count agreeing.
    """

    _join_as_viewer(db_session, project, normal_user, admin_user)
    _seed(db_session, project)
    budget = _VISIBLE_COUNT - 2

    window = _probe(user_client, project, west=-180.0, max_nodes=budget)
    assert window["meta"]["graph_window"]["has_more_nodes"] is True
    assert window["meta"]["in_bbox_placed_count"] == _VISIBLE_COUNT
    assert len(window["nodes"]) == budget

    tile = _probe(user_client, project, west=-180.0, max_nodes=budget, tile=True)
    assert tile["meta"]["graph_window"]["has_more_nodes"] is True
    assert len(tile["nodes"]) == budget


def test_the_entitled_caller_sees_the_facility_and_its_own_true_flag(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    """The zeros above are an access answer, not a broken bounding box.

    A reader holding the facility's key is entitled to it, so for them the box
    DOES move: thirteen nodes when it encloses the facility and twelve when it
    does not, and the budget the viewer's box fits inside truncates the first
    and not the second.
    """

    secret_id, defined = _seed(db_session, project)
    grant_principal(db_session, defined, AccessPrincipal("user", str(admin_user.id)), "secret")
    db_session.commit()

    encloses = _probe(admin_client, project, west=-180.0)
    misses = _probe(admin_client, project, west=-87.5)
    assert str(secret_id) in {node["id"] for node in encloses["nodes"]}
    assert str(secret_id) not in {node["id"] for node in misses["nodes"]}
    assert encloses["meta"]["in_bbox_placed_count"] == _VISIBLE_COUNT + 1
    assert misses["meta"]["in_bbox_placed_count"] == _VISIBLE_COUNT

    budget = _BUDGET_AT_THE_VIEWERS_POPULATION
    assert (
        _probe(admin_client, project, west=-180.0, max_nodes=budget)["meta"]["graph_window"][
            "has_more_nodes"
        ]
        is True
    )
    assert (
        _probe(admin_client, project, west=-87.5, max_nodes=budget)["meta"]["graph_window"][
            "has_more_nodes"
        ]
        is False
    )
