"""Adversarial sweep over EVERY geographic surface a viewer can reach.

``test_network_geo_window_flag_oracle`` pins the one flag that leaked. This
pins the surfaces around it, because the defect was not "that field was wrong",
it was "a project-wide figure was compared with a box-scoped one", and every
geographic surface has both kinds of figure in it. Covered here and nowhere
else: the ``tile=true`` window, the packed binary artifact's header (a separate
packer, with its own counts and its own ``has_more_nodes``) and the placement
report.

Two formulations, because they fail differently:

  1. :func:`test_no_geographic_surface_distinguishes_a_box_from_empty_ground` --
     one classified facility, nothing else placed, and every box compared with
     the same-shaped box shifted 180 degrees east. A difference anywhere is a
     coordinate.
  2. :func:`test_every_reading_is_a_function_of_the_visible_set_alone` -- fifteen
     visible facilities that stay in the box while its western edge walks across
     the classified one, at every node budget from below the visible count to far
     above the placed total. This is the formulation the original exploit needed:
     the leak only opened once ``max_nodes`` rose above the placed total, so a
     sweep that fixes one budget misses it entirely.

Each has an entitled-caller counterpart. Without them a uniform "nothing here"
could be a broken bounding box rather than an access answer, and both sweeps
would pass while testing nothing.
"""

from __future__ import annotations

import json
import struct
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, col, select, update

import backend.api.network.graph_binary_helpers as binary_helpers
from backend.core.middleware.principal_context import AccessPrincipal
from backend.core.network.projections import materialize_network_graph_projection
from backend.models.access.users import User
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.workspaces.network_graph_projections import (
    NetworkGraphProjection,
    NetworkGraphProjectionNode,
)
from backend.modules.metering.request_admission import admission
from backend.modules.permissions.role_lookup import role_id_for_key
from backend.tests.support.geo_seed_helpers import LAT_LON_BINDING, place_facility
from backend.tests.support.guest_access import (
    AthleteKeys,
    define_dimension,
    grant_principal,
    restrict_entity,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


_SECRET_LON = -86.6035
_SECRET_LAT = 34.7451

# Facilities a viewer may see, clustered well east of the secret, so a
# western-edge bisection moves only the protected one in or out of the box.
# Fifteen of them, because the route floors ``max_nodes`` at 10: with fewer
# visible facilities than that no budget can truncate the visible population,
# and the budgets that straddle it are exactly where the flag used to leak.
_VISIBLE = {
    f"Plant {index:02d}": (-80.98 + index * 0.05, 34.60 + index * 0.01) for index in range(15)
}


@pytest.fixture(autouse=True)
def _facility_binding(facility_geo_binding) -> None:
    facility_geo_binding(LAT_LON_BINDING)


@pytest.fixture(autouse=True)
def _room_for_the_sweep(monkeypatch: pytest.MonkeyPatch) -> None:
    """Lift the packed-window build budget for the duration of the sweep.

    The budget is a cache-thrash guard, not an access control: it counts
    distinct artifacts built per project per minute, and this sweep deliberately
    draws several hundred distinct bounding boxes. Left in place it turns the
    later probes into 429s, which is noise that depends on probe ORDER and would
    both hide a real difference and manufacture a false one. Its own behaviour is
    pinned in ``test_network_graph_color_properties_api``.
    """

    monkeypatch.setattr(binary_helpers, "INLINE_WINDOW_BUILDS_PER_MINUTE", 100_000)
    # Admission's once-a-second usage flush would commit the one session this
    # test and its requests share, from another thread, while a probe reads.
    monkeypatch.setattr(admission, "_ensure_maintenance", lambda: None)


def _materialize(
    session: Session, project: Project, positions: dict[uuid.UUID, tuple[float, float]]
) -> None:
    projection = materialize_network_graph_projection(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    session.commit()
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


def _restrict(session: Session, project: Project, entity_id: uuid.UUID) -> AthleteKeys:
    defined = define_dimension(session, project, "clearance", ["secret"])
    restrict_entity(session, defined, entity_id, "secret")
    session.commit()
    return defined


def _make_viewer(session: Session, project: Project, user: User, added_by: User) -> None:
    """Join ``user`` to the project's organization and give them the viewer role."""
    user.tenant_id = project.tenant_id
    session.add(user)
    session.add(
        ProjectMember(
            project_id=project.id,
            user_id=user.id,
            role_id=role_id_for_key(session, key="viewer", tenant_id=project.tenant_id),
            added_by=added_by.id,
        )
    )
    session.commit()


def _entitle(session: Session, defined: AthleteKeys, user: User) -> None:
    grant_principal(session, defined, AccessPrincipal("user", str(user.id)), "secret")
    session.commit()


def _seed_lone_secret(session: Session, project: Project) -> AthleteKeys:
    entity = place_facility(
        session,
        project,
        "Classified Plant",
        lon=_SECRET_LON,
        lat=_SECRET_LAT,
    )
    session.commit()
    _materialize(session, project, {entity.id: (_SECRET_LON, _SECRET_LAT)})
    return _restrict(session, project, entity.id)


def _ring(min_lon: float, min_lat: float, max_lon: float, max_lat: float) -> dict:
    return {
        "type": "Polygon",
        "coordinates": [
            [
                [min_lon, min_lat],
                [max_lon, min_lat],
                [max_lon, max_lat],
                [min_lon, max_lat],
                [min_lon, min_lat],
            ]
        ],
    }


def _binary_header(payload: bytes) -> dict[str, Any]:
    header_size = struct.unpack_from("<I", payload, 8)[0]
    return json.loads(payload[12 : 12 + header_size])


# Header fields that are a pure echo of the request or of where the artifact
# was stored. They move with the bounding box by construction and say nothing
# about what is in it. ``bounds`` is the packed nodes' own extent and IS
# content, so it is deliberately not on this list.
_REQUEST_ECHO_HEADER_KEYS = {"bbox", "bbox_token", "blob_key", "sha256"}


def _redacted_binary_header(payload: bytes) -> dict[str, Any]:
    header = _binary_header(payload)
    return {key: value for key, value in header.items() if key not in _REQUEST_ECHO_HEADER_KEYS}


def _json_window(
    client: TestClient,
    project: Project,
    box: tuple[float, float, float, float],
    *,
    max_nodes: int,
    tile: bool = False,
    entity_types: list[str] | None = None,
) -> dict[str, Any]:
    min_lon, min_lat, max_lon, max_lat = box
    params: dict[str, Any] = {
        "project_id": str(project.id),
        "space": "lnglat",
        "min_x": min_lon,
        "min_y": min_lat,
        "max_x": max_lon,
        "max_y": max_lat,
        "max_nodes": max_nodes,
    }
    if tile:
        params["tile"] = "true"
    if entity_types is not None:
        params["entity_types"] = entity_types
    response = client.get("/api/network/graph", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def _canonical(value: Any) -> str:
    """One hashable, order-stable rendering, so probes can go in a set."""

    return json.dumps(value, sort_keys=True, default=str)


def _named_nodes(body: dict[str, Any]) -> list[Any]:
    """Node rows with the entity id dropped.

    The id is a per-row identifier the caller already holds for every row it
    was given; what has to be compared is everything else, which is what says
    WHAT is in the box.
    """

    rows = []
    for node in body["nodes"]:
        if isinstance(node, dict):
            rows.append({key: value for key, value in node.items() if key != "id"})
        else:
            # Tile nodes are positional arrays whose first slot is the id.
            rows.append(node[1:])
    return sorted(rows, key=_canonical)


def _window_observables(body: dict[str, Any]) -> str:
    meta = body["meta"]
    return _canonical(
        {
            "node_rows": _named_nodes(body),
            "edge_count": len(body["edges"]),
            "returned_nodes": meta["returned_nodes"],
            "returned_edges": meta["returned_edges"],
            "in_bbox_placed_count": meta.get("in_bbox_placed_count"),
            "type_counts": meta["type_counts"],
            "relationship_type_counts": meta["relationship_type_counts"],
            "graph_window": meta["graph_window"],
            "geo_placement": meta["geo_placement"],
            "total_entities": meta["total_entities"],
            "total_relationships": meta["total_relationships"],
        }
    )


def _region_select(
    client: TestClient, project: Project, box: tuple[float, float, float, float]
) -> str:
    response = client.post(
        "/api/network/geo/region-select",
        json={"project_id": str(project.id), "polygon": _ring(*box)},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    return _canonical(
        {key: value for key, value in body.items() if key != "entity_ids"}
        | {"returned_ids": len(body["entity_ids"])}
    )


def _binary_window(
    client: TestClient,
    project: Project,
    box: tuple[float, float, float, float],
    *,
    max_nodes: int,
) -> str:
    min_lon, min_lat, max_lon, max_lat = box
    response = client.get(
        "/api/network/graph/binary",
        params={
            "project_id": str(project.id),
            "space": "lnglat",
            "min_x": min_lon,
            "min_y": min_lat,
            "max_x": max_lon,
            "max_y": max_lat,
            "max_nodes": max_nodes,
        },
    )
    assert response.status_code == 200, response.text
    # The header, not the byte length: the header carries the bounding box the
    # caller asked for, so a wider box is a longer artifact for reasons that
    # have nothing to do with what is inside it. Every ARRAY's byte length is
    # in the header's own ``arrays`` manifest and is compared.
    return _canonical(_redacted_binary_header(response.content))


def _observe_everything(
    client: TestClient, project: Project, box: tuple[float, float, float, float]
) -> str:
    """Every geographic surface, at every budget that changes the answer."""

    observed: list[Any] = []
    # Straddling the visible count (15) and then far above the placed total,
    # which is the request the original exploit made: above the placed total
    # the budget disjunct can never fire, so a flag built from a project-wide
    # total reduces to "this box misses a placed node" and bisects.
    for max_nodes in (10, 14, 15, 16, 500):
        observed.append(
            _window_observables(_json_window(client, project, box, max_nodes=max_nodes))
        )
        observed.append(
            _window_observables(_json_window(client, project, box, max_nodes=max_nodes, tile=True))
        )
        observed.append(_binary_window(client, project, box, max_nodes=max_nodes))
    observed.append(
        _window_observables(
            _json_window(client, project, box, max_nodes=500, entity_types=["facility"])
        )
    )
    observed.append(_region_select(client, project, box))
    return _canonical(observed)


def _control_box(box: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
    min_lon, min_lat, max_lon, max_lat = box
    assert max_lon + 180.0 <= 180.0, box
    return (min_lon + 180.0, min_lat, max_lon + 180.0, max_lat)


def test_no_geographic_surface_distinguishes_a_box_from_empty_ground(
    user_client: TestClient,
    db_session: Session,
    project: Project,
    normal_user: User,
    admin_user: User,
) -> None:
    _make_viewer(db_session, project, normal_user, admin_user)
    _seed_lone_secret(db_session, project)

    lon_lo, lon_hi = -180.0, 0.0
    lat_lo, lat_hi = -90.0, 90.0
    leaks: list[tuple] = []
    probes = 0

    for _ in range(12):
        lon_mid = (lon_lo + lon_hi) / 2
        for box in ((lon_lo, lat_lo, lon_mid, lat_hi), (lon_mid, lat_lo, lon_hi, lat_hi)):
            probes += 1
            observed = _observe_everything(user_client, project, box)
            control = _observe_everything(user_client, project, _control_box(box))
            if observed != control:
                leaks.append((box, observed, control))
        if _SECRET_LON <= lon_mid:
            lon_hi = lon_mid
        else:
            lon_lo = lon_mid

        lat_mid = (lat_lo + lat_hi) / 2
        for box in ((lon_lo, lat_lo, lon_hi, lat_mid), (lon_lo, lat_mid, lon_hi, lat_hi)):
            probes += 1
            observed = _observe_everything(user_client, project, box)
            control = _observe_everything(user_client, project, _control_box(box))
            if observed != control:
                leaks.append((box, observed, control))
        if _SECRET_LAT <= lat_mid:
            lat_hi = lat_mid
        else:
            lat_lo = lat_mid

    assert lon_hi - lon_lo < 1e-1
    assert lat_hi - lat_lo < 1e-1
    assert leaks == [], (
        f"{len(leaks)} of {probes} probes were distinguishable from empty ground; "
        f"first leak: box={leaks[0][0]}\nobserved={leaks[0][1]}\ncontrol={leaks[0][2]}"
    )

    tight = (
        _SECRET_LON - 0.001,
        _SECRET_LAT - 0.001,
        _SECRET_LON + 0.001,
        _SECRET_LAT + 0.001,
    )
    assert _observe_everything(user_client, project, tight) == _observe_everything(
        user_client, project, _control_box(tight)
    )


def test_the_same_sweep_finds_it_for_an_entitled_caller(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    """The control on the control: the tight box does hold the facility.

    Without this, a uniform "nothing here" could be a broken bounding box
    rather than an access answer, and the sweep above would be vacuous.
    """

    _entitle(db_session, _seed_lone_secret(db_session, project), admin_user)
    tight = (
        _SECRET_LON - 0.001,
        _SECRET_LAT - 0.001,
        _SECRET_LON + 0.001,
        _SECRET_LAT + 0.001,
    )
    assert _observe_everything(admin_client, project, tight) != _observe_everything(
        admin_client, project, _control_box(tight)
    )


def _seed_crowded_map(session: Session, project: Project) -> AthleteKeys:
    """Fifteen facilities a viewer may see, plus one classified facility west of them."""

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
    _materialize(session, project, positions)
    return _restrict(session, project, secret.id)


# Western edges walking across the secret's longitude. Every one of them leaves
# all fifteen visible facilities inside the box, so the ONLY thing that changes
# between them is whether the box holds the classified facility.
_WESTERN_EDGES = [-180.0, -120.0, -90.0, -87.0, -86.7, -86.61, -86.6035, -86.60, -86.0, -81.5]
_EAST_OF_EVERYTHING = -70.0


def test_every_reading_is_a_function_of_the_visible_set_alone(
    user_client: TestClient,
    db_session: Session,
    project: Project,
    normal_user: User,
    admin_user: User,
) -> None:
    """The exploit's own move, against every surface and every budget.

    Sweep the box's western edge across the classified facility while all
    fifteen visible facilities stay inside it. The visible content of the box
    is identical at every edge, so every reading must be too -- including the
    budgets that straddle the visible count, where a truncation flag is
    genuinely true, and the budgets above the placed total, where the original
    leak opened.
    """

    _make_viewer(db_session, project, normal_user, admin_user)
    _seed_crowded_map(db_session, project)

    readings = {
        west: _observe_everything(user_client, project, (west, 20.0, _EAST_OF_EVERYTHING, 50.0))
        for west in _WESTERN_EDGES
    }
    distinct = set(readings.values())
    differing = [
        west for west, reading in readings.items() if reading != readings[_WESTERN_EDGES[0]]
    ]
    assert len(distinct) == 1, (
        f"{len(differing)} of {len(_WESTERN_EDGES)} western edges read differently from "
        f"the widest box; first at west={differing[0] if differing else None}"
    )


def test_the_same_edges_move_for_an_entitled_caller(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    """The control: those edges really do straddle the facility.

    Without it, a uniform reading across the ladder could mean the ladder never
    crossed the coordinate rather than that the coordinate is unreadable.
    """

    _entitle(db_session, _seed_crowded_map(db_session, project), admin_user)

    readings = {
        west: _observe_everything(admin_client, project, (west, 20.0, _EAST_OF_EVERYTHING, 50.0))
        for west in _WESTERN_EDGES
    }
    assert len(set(readings.values())) > 1


def test_the_placement_report_carries_no_position_and_does_not_move_with_a_box(
    user_client: TestClient,
    db_session: Session,
    project: Project,
    normal_user: User,
    admin_user: User,
) -> None:
    """The report discloses a project-wide count and nothing positional.

    It takes no bounding box, so it cannot be bisected. What has to hold is
    that it is genuinely constant -- the same answer however the map is being
    read -- and that no coordinate appears in it.
    """

    _make_viewer(db_session, project, normal_user, admin_user)
    _seed_lone_secret(db_session, project)

    def report() -> dict:
        response = user_client.get(
            "/api/network/geo/placement-report", params={"project_id": str(project.id)}
        )
        assert response.status_code == 200, response.text
        return response.json()

    baseline = report()
    for box in (
        (-180.0, -90.0, 0.0, 90.0),
        (_SECRET_LON - 0.001, _SECRET_LAT - 0.001, _SECRET_LON + 0.001, _SECRET_LAT + 0.001),
        (0.0, -90.0, 180.0, 90.0),
    ):
        _observe_everything(user_client, project, box)
        assert report() == baseline

    serialized = json.dumps(baseline)
    for ordinate in (str(_SECRET_LON), str(_SECRET_LAT), str(abs(_SECRET_LON))):
        assert ordinate not in serialized, (ordinate, serialized)
    # The one placed facility is classified, so this caller's report counts nothing.
    assert baseline["totals"]["placed"] == 0


def test_the_clip_surface_is_closed_to_the_caller_this_sweep_models(
    user_client: TestClient,
    db_session: Session,
    project: Project,
    normal_user: User,
    admin_user: User,
) -> None:
    """``spatial-clip`` is the one geographic surface a viewer cannot reach.

    It is in this sweep because the sweep enumerates surfaces, not because a
    clip reads placements -- it does not; it reads a DataTable's own GEOMETRY
    column. What has to hold is that the caller the sweep models gets the same
    answer from it whatever they draw, and that a denied clip never leaves a
    table behind, because a derived asset appearing is itself an observation.
    The clip's own behaviour for an entitled caller is
    ``test_network_geo_spatial_clip``.
    """

    _make_viewer(db_session, project, normal_user, admin_user)
    _seed_lone_secret(db_session, project)

    def tables() -> set[uuid.UUID]:
        db_session.expire_all()
        return {
            row.id
            for row in db_session.scalars(
                select(DataTable).where(col(DataTable.project_id) == project.id)
            ).all()
        }

    before = tables()
    answers = set()
    for box in (
        (_SECRET_LON - 0.001, _SECRET_LAT - 0.001, _SECRET_LON + 0.001, _SECRET_LAT + 0.001),
        _control_box(
            (_SECRET_LON - 0.001, _SECRET_LAT - 0.001, _SECRET_LON + 0.001, _SECRET_LAT + 0.001)
        ),
        (-180.0, -90.0, 0.0, 90.0),
    ):
        response = user_client.post(
            "/api/network/geo/spatial-clip",
            json={
                "project_id": str(project.id),
                "datatable_id": str(uuid.uuid4()),
                "polygon": _ring(*box),
                "target_table_name": "probe",
            },
        )
        answers.add((response.status_code, _canonical(response.json())))
    assert len(answers) == 1, answers
    assert next(iter(answers))[0] == 404
    assert tables() == before
