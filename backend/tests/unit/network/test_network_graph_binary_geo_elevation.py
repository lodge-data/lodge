"""``node_z`` on the wire: the third coordinate, and what its absence means.

The packed artifact is the ONLY way a mark's position reaches the client, so
this is where ground elevation either arrives or silently does not. Two things
are pinned here and neither is visible from the placement tests:

* an UNKNOWN elevation packs as NaN, never 0. Zero is a real elevation, and a
  0 in this array draws a Colorado facility 1,700 m underground while looking
  exactly like data.
* the array exists in GEOGRAPHIC space only. A relational artifact carrying a
  node_z would be an array the client walks past at best, and at worst a third
  coordinate applied to a force-layout position that has no elevation at all.
"""

from __future__ import annotations

import json
import math
import struct
import uuid
from typing import Any

import pytest
from sqlmodel import Session, col, update

from backend.core.network.projections.binary import cache as binary_cache
from backend.core.network.projections.binary import constants as binary_constants
from backend.core.network.projections.binary.cache import (
    ensure_network_graph_binary_window_artifact,
)
from backend.core.network.projections.binary.constants import (
    NETWORK_GRAPH_BINARY_FORMAT,
    NETWORK_GRAPH_BINARY_MAGIC,
)
from backend.core.network.projections.windows.space import SPACE_LNGLAT, SPACE_PROJECTION
from backend.models.base import utcnow
from backend.models.knowledge.entity_geo_positions import EntityGeoPosition
from backend.models.projects.projects import Project
from backend.models.workspaces.network_graph_projections import (
    NetworkGraphProjection,
)
from backend.modules.object_storage.base import ObjectNotFoundError
from backend.tests.unit.network.test_network_graph_binary_geo_window import (
    _forget_prewarmed_artifacts,
    _seed_two_city_graph,
)

pytestmark = pytest.mark.unit

# Huntsville is 193 m above sea level; Seattle Depot is left unsampled so the
# same artifact carries a known elevation and an unknown one.
_HUNTSVILLE_ELEVATION_M = 193.0


class _Storage:
    """Object storage in memory.

    Carries ``put_keys`` and ``deleted_keys`` because the shared
    ``_forget_prewarmed_artifacts`` helper clears them: reusing that helper is
    what keeps this file testing the same "cold artifact" starting state as the
    window tests rather than a second, subtly different one.
    """

    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.put_keys: list[str] = []
        self.deleted_keys: list[str] = []

    def put(self, key: str, data: bytes, content_type: str | None = None) -> None:
        self.put_keys.append(key)
        self.objects[key] = data

    def get(self, key: str) -> bytes:
        try:
            return self.objects[key]
        except KeyError as exc:
            raise ObjectNotFoundError(key) from exc

    def delete(self, key: str) -> None:
        self.deleted_keys.append(key)
        self.objects.pop(key, None)


@pytest.fixture(name="storage")
def _storage(monkeypatch: pytest.MonkeyPatch) -> _Storage:
    backend = _Storage()
    monkeypatch.setattr(binary_cache, "get_object_storage", lambda: backend)
    binary_constants._WINDOW_PAYLOAD_MEMORY_CACHE.clear()
    return backend


def _decode(payload: bytes) -> tuple[dict[str, Any], dict[str, list[float]]]:
    """Read the header and the float32 arrays back out of a packed artifact.

    Deliberately a separate reader rather than a call into the packer's own
    helpers: a decoder that shares the encoder's code cannot catch a layout the
    encoder describes wrongly, which is the failure that reaches a client.
    """

    assert payload.startswith(NETWORK_GRAPH_BINARY_MAGIC)
    header_start = len(NETWORK_GRAPH_BINARY_MAGIC)
    (header_length,) = struct.unpack("<I", payload[header_start : header_start + 4])
    body_start = header_start + 4 + header_length
    header = json.loads(payload[header_start + 4 : body_start])
    body_start += (4 - (body_start % 4)) % 4

    sizes = {
        "float32": 4,
        "float64": 8,
        "uint32": 4,
        "uint16": 2,
        "uint8": 1,
        "int32": 4,
        "int16": 2,
        "int8": 1,
    }
    codes = {
        "float32": "f",
        "float64": "d",
        "uint32": "I",
        "uint16": "H",
        "uint8": "B",
        "int32": "i",
        "int16": "h",
        "int8": "b",
    }
    arrays: dict[str, list[float]] = {}
    offset = body_start
    for name, array_type, count in header["arrays"]:
        width = sizes[array_type]
        if array_type != "uint8":
            offset += (4 - (offset % 4)) % 4
        raw = payload[offset : offset + width * count]
        arrays[name] = list(struct.unpack(f"<{count}{codes[array_type]}", raw))
        offset += width * count
    return header, arrays


def _place_with_elevation(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    elevations: dict[uuid.UUID, float | None],
) -> None:
    """Set the elevation on the SIDECAR and let the pass carry it.

    Deliberately not written onto the projected nodes. A geographic read
    re-applies placement from ``entity_geo_positions``, so a fixture that set
    ``geo_z`` directly would have it overwritten before the artifact was packed
    -- and would prove only that this test can write to a column.
    """

    for entity_id, elevation in elevations.items():
        session.execute(
            update(EntityGeoPosition)
            .where(col(EntityGeoPosition.entity_id) == entity_id)
            .values(ground_elevation_m=elevation, updated_at=utcnow())
        )
    session.commit()
    session.refresh(projection)


def test_a_geographic_artifact_carries_the_ground_under_each_mark(
    db_session: Session, project: Project, storage: _Storage
) -> None:
    projection, south, north = _seed_two_city_graph(db_session, project)
    _place_with_elevation(
        db_session,
        projection=projection,
        elevations={
            south.id: _HUNTSVILLE_ELEVATION_M,
            # Placed, and its ground height never sampled. The ordinary state
            # of a deployment with no terrain source, in the same artifact.
            north.id: None,
        },
    )
    _forget_prewarmed_artifacts(db_session, projection=projection, storage=storage)

    payload, _metadata = ensure_network_graph_binary_window_artifact(
        db_session,
        projection=projection,
        max_nodes=64,
        max_edges=256,
        space=SPACE_LNGLAT,
        bbox=(-180.0, -85.0, 180.0, 85.0),
    )
    header, arrays = _decode(payload)

    assert header["format"] == NETWORK_GRAPH_BINARY_FORMAT
    assert ["node_z", "float32", header["node_count"]] in header["arrays"]
    node_z = arrays["node_z"]
    assert len(node_z) == header["node_count"]
    known = [value for value in node_z if not math.isnan(value)]
    unknown = [value for value in node_z if math.isnan(value)]
    assert known == [pytest.approx(_HUNTSVILLE_ELEVATION_M)]
    # NaN, not 0. A zero here is a real elevation and would be drawn as one.
    assert len(unknown) == 1
    assert 0.0 not in node_z


def test_node_z_sits_with_the_coordinates_and_leaves_the_edge_array_last(
    db_session: Session, project: Project, storage: _Storage
) -> None:
    """Position is part of the contract. ``edge_evidence_class`` must stay the
    LAST array -- the public embed strips it by name and by position -- and
    node_z belongs with the coordinates it is the third component of."""

    projection, south, north = _seed_two_city_graph(db_session, project)
    _place_with_elevation(
        db_session,
        projection=projection,
        elevations={south.id: 193.0, north.id: 56.0},
    )
    _forget_prewarmed_artifacts(db_session, projection=projection, storage=storage)

    payload, _metadata = ensure_network_graph_binary_window_artifact(
        db_session,
        projection=projection,
        max_nodes=64,
        max_edges=256,
        space=SPACE_LNGLAT,
        bbox=(-180.0, -85.0, 180.0, 85.0),
    )
    header, _arrays = _decode(payload)
    names = [name for name, _type, _count in header["arrays"]]

    assert names[-1] == "edge_evidence_class"
    assert names.index("node_z") == names.index("node_y_low") + 1
    assert names.index("node_z") < names.index("node_degree")


def test_a_relational_artifact_has_no_elevation_array(
    db_session: Session, project: Project, storage: _Storage
) -> None:
    """Elevation is a fact about a place. A force-layout coordinate has none,
    so the array is absent entirely rather than present and full of NaN --
    which is also why a decoder must read the header's array list rather than
    assume a fixed layout."""

    projection, _south, _north = _seed_two_city_graph(db_session, project)
    _forget_prewarmed_artifacts(db_session, projection=projection, storage=storage)

    payload, _metadata = ensure_network_graph_binary_window_artifact(
        db_session,
        projection=projection,
        max_nodes=64,
        max_edges=256,
        space=SPACE_PROJECTION,
        bbox=None,
    )
    header, arrays = _decode(payload)
    names = [name for name, _type, _count in header["arrays"]]

    assert "node_z" not in names
    assert "node_z" not in arrays
    assert "node_x_low" not in names


def test_a_geographic_read_refreshes_stale_placement_before_packing(
    db_session: Session, project: Project, storage: _Storage
) -> None:
    """THE GATE. Without the ensure-call on the geographic read this fails, and
    the whole placement-version mechanism is inert.

    Placement is otherwise re-applied only by the materializer, which is gated
    on the GRAPH revision -- so a change that moves the placement signature and
    nothing else never reaches the projection:
    after both elevation migrations and a full re-materialization,
    geo_placement_version stayed 1 and geo_z was NULL on every node while
    the sidecar held their elevations. The bump made the staleness detectable and
    nothing detected it.

    So: fill the sidecar, read a window WITHOUT calling any placement function,
    and the packed artifact must carry the elevation.
    """

    projection, south, north = _seed_two_city_graph(db_session, project)
    _forget_prewarmed_artifacts(db_session, projection=projection, storage=storage)
    signature_before = projection.geo_placement_signature

    # Only the sidecar moves. Nothing here touches the projection.
    _place_with_elevation(
        db_session, projection=projection, elevations={south.id: 193.0, north.id: 56.0}
    )

    payload, _metadata = ensure_network_graph_binary_window_artifact(
        db_session,
        projection=projection,
        max_nodes=64,
        max_edges=256,
        space=SPACE_LNGLAT,
        bbox=(-180.0, -85.0, 180.0, 85.0),
    )
    _header, arrays = _decode(payload)

    assert sorted(arrays["node_z"]) == [pytest.approx(56.0), pytest.approx(193.0)]
    # The refresh is what did it, not a coincidence of ordering.
    assert projection.geo_placement_signature != signature_before


def test_a_relational_read_does_not_re_apply_placement(
    db_session: Session, project: Project, storage: _Storage
) -> None:
    """The gate is on the GEOGRAPHIC read only. A relational window serves
    force-layout coordinates that placement has no part in, and making every
    relational reader pay a placement freshness query -- and occasionally the
    pass itself, under the projection lock -- would be a cost with nothing on
    the other side of it."""

    projection, south, _north = _seed_two_city_graph(db_session, project)
    _forget_prewarmed_artifacts(db_session, projection=projection, storage=storage)
    _place_with_elevation(db_session, projection=projection, elevations={south.id: 193.0})
    signature_before = projection.geo_placement_signature

    ensure_network_graph_binary_window_artifact(
        db_session,
        projection=projection,
        max_nodes=64,
        max_edges=256,
        space=SPACE_PROJECTION,
        bbox=None,
    )

    assert projection.geo_placement_signature == signature_before


def test_a_large_projection_is_refreshed_by_the_worker_rather_than_the_reader(
    db_session: Session, project: Project, storage: _Storage, monkeypatch: pytest.MonkeyPatch
) -> None:
    """THE CAP. The pass runs under the projection advisory lock, so its
    duration is not a slow request -- it is a window in which every other
    reader of that projection queues behind it. The cost is linear
    in nodes, so a very large projection would block its readers for seconds.

    So above the cap the reader serves the artifact it already has and hands
    the pass to the worker. One stale render on a projection that large is a
    better trade than a fleet of readers blocked; the next read is correct.
    """

    from backend.core.network.projections import geo_placement
    from backend.modules.ontology.geo import elevation_enqueue

    sent: list[str] = []
    monkeypatch.setattr(elevation_enqueue, "_send", lambda project_id: sent.append(str(project_id)))
    projection, south, north = _seed_two_city_graph(db_session, project)
    _forget_prewarmed_artifacts(db_session, projection=projection, storage=storage)
    # One node is over the cap for this test, so the fixture stays small.
    monkeypatch.setattr(geo_placement, "MAX_INLINE_GEO_PLACEMENT_NODES", 1)
    _place_with_elevation(
        db_session, projection=projection, elevations={south.id: 193.0, north.id: 56.0}
    )
    signature_before = projection.geo_placement_signature

    payload, _metadata = ensure_network_graph_binary_window_artifact(
        db_session,
        projection=projection,
        max_nodes=64,
        max_edges=256,
        space=SPACE_LNGLAT,
        bbox=(-180.0, -85.0, 180.0, 85.0),
    )
    _header, arrays = _decode(payload)

    # Served stale, exactly once, without blocking on the pass.
    assert all(math.isnan(value) for value in arrays["node_z"])
    assert projection.geo_placement_signature == signature_before
    # And the work was handed off rather than dropped.
    assert sent == [str(project.id)]


def test_a_small_projection_is_still_refreshed_by_the_reader(
    db_session: Session, project: Project, storage: _Storage, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The other side of the cap, and the common case: every project anyone is
    actually looking at is correct on the FIRST read, with no staleness window
    and no message."""

    from backend.modules.ontology.geo import elevation_enqueue

    sent: list[str] = []
    monkeypatch.setattr(elevation_enqueue, "_send", lambda project_id: sent.append(str(project_id)))
    projection, south, north = _seed_two_city_graph(db_session, project)
    _forget_prewarmed_artifacts(db_session, projection=projection, storage=storage)
    _place_with_elevation(
        db_session, projection=projection, elevations={south.id: 193.0, north.id: 56.0}
    )

    payload, _metadata = ensure_network_graph_binary_window_artifact(
        db_session,
        projection=projection,
        max_nodes=64,
        max_edges=256,
        space=SPACE_LNGLAT,
        bbox=(-180.0, -85.0, 180.0, 85.0),
    )
    _header, arrays = _decode(payload)

    assert sorted(arrays["node_z"]) == [pytest.approx(56.0), pytest.approx(193.0)]
    assert sent == []
