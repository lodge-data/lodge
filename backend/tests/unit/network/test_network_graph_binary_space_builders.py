"""Regressions for the space-aware full/overview/ids builders and the public embed.

Three claims are under test here.

*Geography packs only placed nodes, at full precision.* The full, overview and
ids artifacts in ``lnglat`` pack exactly ``geo_node_count`` nodes and carry a
float32 high/low split whose reconstruction is sub-micron. A float32-only pack
quantizes a CONUS longitude to a 7.6e-6 degree grid (0.85 m, so up to 0.42 m of
error, and worse past 128 degrees), and packing offsets for ``LNGLAT_OFFSETS``
instead would be off by tens of kilometres at that extent.

*Evidence rides in every space.* ``edge_evidence_class`` is the LAST array in
every builder that packs edges at all, because ``readArrays`` walks
``header.arrays`` sequentially.

*The public embed never republishes it.* Which supply links are model-guessed
is an internal judgement, and it is stripped by name so that appending another
array upstream cannot shift it back into the payload.
"""

from __future__ import annotations

import json
import struct
import uuid
from typing import Any

import pytest
from sqlmodel import Session, col, update

from backend.core.network.projections import materialize_network_graph_projection
from backend.core.network.projections.binary.builders_full import (
    build_network_graph_binary_artifact,
)
from backend.core.network.projections.binary.builders_ids import (
    build_network_graph_binary_ids_artifact,
)
from backend.core.network.projections.binary.builders_overview import (
    build_network_graph_binary_overview_artifact,
)
from backend.core.network.projections.binary.builders_window import (
    build_network_graph_binary_window,
)
from backend.core.network.projections.binary.packing import (
    EDGE_EVIDENCE_CLASS_ARRAY,
    _float64_split,
)
from backend.core.network.projections.binary.public_format import _unpack_payload
from backend.core.network.projections.binary.public_transform import (
    transform_public_payload_to_bytes,
)
from backend.core.network.projections.gated_counts import GatedProjectionCounts
from backend.core.network.projections.windows.space import SPACE_LNGLAT, SPACE_PROJECTION
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.projects.projects import Project
from backend.models.workspaces.network_graph_projections import (
    NetworkGraphProjection,
    NetworkGraphProjectionEdge,
    NetworkGraphProjectionNode,
)
from backend.modules.asset_graph.artifacts.public_binary_headers import public_graph_header

pytestmark = pytest.mark.unit

# A CONUS spread, deliberately: the precision and projection-error arguments
# are about national extent, and a metro-sized fixture would pass either way.
_HUNTSVILLE = (-86.5861234567, 34.7304123456)
_SEATTLE = (-122.3351234567, 47.6081234567)


def _entity(project: Project, name: str) -> Entity:
    return Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="facility",
        canonical_name=name,
        mention_count=5,
    )


def _seed(
    session: Session,
    project: Project,
) -> tuple[NetworkGraphProjection, Entity, Entity, Entity]:
    """Two placed facilities and one that never geocoded, joined by two links."""

    south = _entity(project, "Huntsville Plant")
    north = _entity(project, "Seattle Depot")
    unplaced = _entity(project, "Unlocated Supplier")
    session.add_all([south, north, unplaced])
    session.flush()
    session.add_all(
        [
            EntityRelationship(
                tenant_id=project.tenant_id,
                project_id=project.id,
                from_entity_id=south.id,
                to_entity_id=north.id,
                relationship_type="supplies",
                properties={},
            ),
            EntityRelationship(
                tenant_id=project.tenant_id,
                project_id=project.id,
                from_entity_id=unplaced.id,
                to_entity_id=south.id,
                relationship_type="supplies",
                properties={},
            ),
        ]
    )
    session.commit()

    projection = materialize_network_graph_projection(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    session.commit()
    _place(session, projection=projection, positions={south.id: _HUNTSVILLE, north.id: _SEATTLE})
    return projection, south, north, unplaced


def _place(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    positions: dict[uuid.UUID, tuple[float, float]],
) -> None:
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
            geo_unplaceable_count=1,
            geo_placement_signature="placement-signature-1",
        )
    )
    session.commit()
    session.refresh(projection)


def _header(payload: bytes) -> dict[str, Any]:
    header_size = struct.unpack_from("<I", payload, 8)[0]
    return json.loads(payload[12 : 12 + header_size])


def _array_names(header: dict[str, Any]) -> list[str]:
    return [str(spec[0]) for spec in header["arrays"]]


def _read_float32(payload: bytes, header: dict[str, Any], name: str) -> list[float]:
    """Walk the arrays exactly as the client parser does, then decode one."""

    widths = {"float32": 4, "float64": 8, "uint32": 4, "uint16": 2, "int32": 4, "int16": 2}
    header_size = struct.unpack_from("<I", payload, 8)[0]
    offset = 12 + header_size
    offset += (4 - (offset % 4)) % 4
    for spec_name, array_type, length in header["arrays"]:
        width = widths.get(array_type, 1)
        if array_type != "uint8":
            offset += (4 - (offset % 4)) % 4
        end = offset + int(length) * width
        if spec_name == name:
            code = "f" if width == 4 else "d"
            return list(struct.unpack(f"<{int(length)}{code}", payload[offset:end]))
        offset = end
    raise AssertionError(f"array {name} is not in the payload")


def test_lnglat_full_artifact_packs_only_placed_nodes(
    db_session: Session,
    project: Project,
) -> None:
    """``matching.py`` compares the lnglat node count to ``geo_node_count``.

    If the geographic builder packed every projected node instead, the
    predicate could never hold and every request would rebuild, upload and
    UPDATE while reporting itself as warm.
    """

    projection, _south, _north, unplaced = _seed(db_session, project)
    assert projection.geo_node_count < projection.node_count

    payload, artifact = build_network_graph_binary_artifact(
        db_session,
        projection=projection,
        include_labels=True,
        space=SPACE_LNGLAT,
    )
    header = _header(payload)
    assert header["node_count"] == projection.geo_node_count
    assert artifact["node_count"] == projection.geo_node_count
    assert str(unplaced.id) not in header["node_ids"]
    # The link into the unplaced supplier has no honest geometry, so it is
    # absent rather than drawn to a fallback point.
    assert header["edge_count"] == 1


def test_lnglat_header_declares_space_and_placement(
    db_session: Session,
    project: Project,
) -> None:
    projection, _south, _north, _unplaced = _seed(db_session, project)
    payload, artifact = build_network_graph_binary_artifact(
        db_session,
        projection=projection,
        include_labels=False,
        space=SPACE_LNGLAT,
    )
    header = _header(payload)
    assert header["coordinate_space"] == SPACE_LNGLAT
    assert header["geo_placement_signature"] == "placement-signature-1"
    assert header["geo_placement"]["placed"] == projection.geo_node_count
    assert header["geo_placement"]["unplaceable"] == projection.geo_unplaceable_count
    # The breakdown is always present, so "N facilities are missing" always
    # comes with the reasons an operator would act on.
    assert isinstance(header["geo_placement"]["by_reason"], dict)
    # No ``in_bbox_placed_count``, and that is the assertion. An unbounded
    # artifact has no viewport to count inside, so the only value it could
    # report is the number it packed -- a "showing N of N" that can never say
    # the box held more than fit. The field is emitted by the bounded window
    # builder and by nothing else; see the window test below.
    assert "in_bbox_placed_count" not in header
    # The predicates read these two back off the artifact dict.
    assert artifact["coordinate_space"] == SPACE_LNGLAT
    assert artifact["geo_placement_signature"] == "placement-signature-1"


def test_projection_space_header_declares_itself(
    db_session: Session,
    project: Project,
) -> None:
    """A reader must never have to INFER the space from which arrays exist."""

    projection, _south, _north, _unplaced = _seed(db_session, project)
    payload, artifact = build_network_graph_binary_artifact(
        db_session,
        projection=projection,
        include_labels=True,
    )
    header = _header(payload)
    assert header["coordinate_space"] == SPACE_PROJECTION
    assert artifact["coordinate_space"] == SPACE_PROJECTION
    assert "node_x_low" not in _array_names(header)
    assert "geo_placement" not in header


def test_lnglat_coordinates_reconstruct_below_a_millimetre(
    db_session: Session,
    project: Project,
) -> None:
    """The finding-4 regression, measured rather than asserted.

    float32 alone lands a CONUS longitude on a 7.6e-6 degree grid -- 0.85 m
    spacing, so up to 0.42 m of error, and 1.7 m spacing past 128 degrees --
    which leaves no margin under a sub-metre requirement and jitters against a
    full-precision basemap. ``LNGLAT_OFFSETS``, the alternative the plan
    proposed, is far worse: a first-order Mercator expansion off by roughly
    13 km at 10 degrees from its origin. The high/low split is exact to
    nanometres and needs no origin at all.
    """

    projection, _south, _north, _unplaced = _seed(db_session, project)
    payload, _artifact = build_network_graph_binary_artifact(
        db_session,
        projection=projection,
        include_labels=True,
        space=SPACE_LNGLAT,
    )
    header = _header(payload)
    names = _array_names(header)
    assert names[:4] == ["node_x", "node_y", "node_x_low", "node_y_low"]

    lon_high = _read_float32(payload, header, "node_x")
    lon_low = _read_float32(payload, header, "node_x_low")
    lat_high = _read_float32(payload, header, "node_y")
    lat_low = _read_float32(payload, header, "node_y_low")
    reconstructed = {
        (round(high + low, 9), round(lat_h + lat_l, 9))
        for high, low, lat_h, lat_l in zip(lon_high, lon_low, lat_high, lat_low)
    }
    for lon, lat in (_HUNTSVILLE, _SEATTLE):
        best = min(reconstructed, key=lambda point: abs(point[0] - lon) + abs(point[1] - lat))
        # 1e-8 degrees is ~1.1 mm; the actual residue is nanometres.
        assert abs(best[0] - lon) < 1e-8
        assert abs(best[1] - lat) < 1e-8

    # The high part alone -- which is all a plain float32 pack would carry --
    # is off by centimetres to tens of centimetres, and the low part is what
    # recovers it.
    quantized = struct.unpack("<f", struct.pack("<f", _SEATTLE[0]))[0]
    assert abs(quantized - _SEATTLE[0]) * 111_320 > 0.2


def test_float64_split_is_exact_across_the_globe() -> None:
    for value in (-179.9999987654321, -86.5861234567, 0.0, 43.0731234567, 179.9999987654321):
        high, low = _float64_split(value)
        low32 = struct.unpack("<f", struct.pack("<f", low))[0]
        assert abs((high + low32) - value) < 1e-12


def test_every_edge_builder_appends_evidence_class_last(
    db_session: Session,
    project: Project,
) -> None:
    """Appending is safe; reordering silently misreads every array after it."""

    projection, _south, _north, _unplaced = _seed(db_session, project)
    payloads = [
        build_network_graph_binary_artifact(db_session, projection=projection)[0],
        build_network_graph_binary_artifact(db_session, projection=projection, space=SPACE_LNGLAT)[
            0
        ],
        build_network_graph_binary_overview_artifact(db_session, projection=projection)[0],
        build_network_graph_binary_overview_artifact(
            db_session, projection=projection, space=SPACE_LNGLAT
        )[0],
        build_network_graph_binary_window(
            db_session, projection=projection, max_nodes=64, max_edges=256
        )[0],
    ]
    for payload in payloads:
        names = _array_names(_header(payload))
        assert names[-1] == EDGE_EVIDENCE_CLASS_ARRAY


def test_evidence_class_reflects_the_projected_edge(
    db_session: Session,
    project: Project,
) -> None:
    projection, south, north, _unplaced = _seed(db_session, project)
    db_session.execute(
        update(NetworkGraphProjectionEdge)
        .where(col(NetworkGraphProjectionEdge.projection_id) == projection.id)
        .where(col(NetworkGraphProjectionEdge.from_entity_id) == south.id)
        .where(col(NetworkGraphProjectionEdge.to_entity_id) == north.id)
        .values(evidence_class=0)
    )
    db_session.commit()

    payload, _artifact = build_network_graph_binary_artifact(
        db_session,
        projection=projection,
        space=SPACE_LNGLAT,
    )
    header = _header(payload)
    offset = 12 + struct.unpack_from("<I", payload, 8)[0]
    offset += (4 - (offset % 4)) % 4
    widths = {"float32": 4, "float64": 8, "uint32": 4, "uint16": 2, "int32": 4, "int16": 2}
    for name, array_type, length in header["arrays"]:
        width = widths.get(array_type, 1)
        if array_type != "uint8":
            offset += (4 - (offset % 4)) % 4
        end = offset + int(length) * width
        if name == EDGE_EVIDENCE_CLASS_ARRAY:
            assert list(payload[offset:end]) == [0]
            break
        offset = end
    else:  # pragma: no cover - the array is asserted present above
        raise AssertionError("evidence array missing")


def test_lnglat_ids_artifact_matches_the_lnglat_overview_order(
    db_session: Session,
    project: Project,
) -> None:
    """The id map is an index into the render arrays it accompanies.

    Built in the wrong space it has both the wrong length and the wrong order,
    so every hover resolves to a different facility.
    """

    projection, _south, _north, _unplaced = _seed(db_session, project)
    ids_payload, ids_artifact = build_network_graph_binary_ids_artifact(
        db_session,
        projection=projection,
        space=SPACE_LNGLAT,
    )
    overview_payload, _overview_artifact = build_network_graph_binary_overview_artifact(
        db_session,
        projection=projection,
        space=SPACE_LNGLAT,
    )
    ids_header = _header(ids_payload)
    overview_header = _header(overview_payload)
    assert ids_artifact["node_count"] == projection.geo_node_count
    assert ids_header["node_count"] == overview_header["node_count"]

    labels_payload, labels_artifact = build_network_graph_binary_artifact(
        db_session,
        projection=projection,
        include_labels=True,
        space=SPACE_LNGLAT,
    )
    assert labels_artifact["node_count"] == ids_artifact["node_count"]
    assert _header(labels_payload)["node_labels"] == ids_header["node_labels"]


def test_relational_window_refuses_a_bounding_box(
    db_session: Session,
    project: Project,
) -> None:
    """A bbox would change the KEY without changing a single packed row."""

    projection, _south, _north, _unplaced = _seed(db_session, project)
    with pytest.raises(ValueError):
        build_network_graph_binary_window(
            db_session,
            projection=projection,
            max_nodes=64,
            max_edges=256,
            bbox=(-87.0, 34.0, -86.0, 35.5),
        )


def test_window_builder_delegates_the_geographic_space(
    db_session: Session,
    project: Project,
) -> None:
    projection, _south, _north, _unplaced = _seed(db_session, project)
    payload, artifact = build_network_graph_binary_window(
        db_session,
        projection=projection,
        max_nodes=64,
        max_edges=256,
        space=SPACE_LNGLAT,
        bbox=(-87.0, 34.0, -86.0, 35.5),
    )
    header = _header(payload)
    assert header["coordinate_space"] == SPACE_LNGLAT
    assert artifact["bbox_token"]
    assert header["graph_window"]["mode"] == "geographic"
    # Only the bounded builder counted a viewport, so only it reports one, and
    # it reports the count the BOX holds rather than the count it packed.
    assert header["in_bbox_placed_count"] == 1
    assert header["bbox"]["min_lon"] == pytest.approx(-87.0)


def test_public_embed_strips_evidence_class(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An embed token holder has no context to read provenance correctly."""

    projection, _south, _north, _unplaced = _seed(db_session, project)

    class _Codec:
        def encode_packed(self, entity_bytes: bytes) -> bytes:
            return bytes(32)

    class _Token:
        id = uuid.uuid4()
        token_hash = "token-hash"

    for mode in ("overview", "full"):
        source, _ = (
            build_network_graph_binary_overview_artifact(
                db_session, projection=projection
            )
            if mode == "overview"
            else build_network_graph_binary_artifact(
                db_session, projection=projection, include_labels=False
            )
        )
        payload = transform_public_payload_to_bytes(
            source,
            mode=mode,
            session=db_session,
            projection_id=projection.id,
            codec=_Codec(),
            build_header=lambda header: public_graph_header(
                header,
                token=_Token(),  # type: ignore[arg-type]
                projection=projection,
                counts=GatedProjectionCounts(
                    entities=projection.node_count,
                    relationships=projection.edge_count,
                    communities=projection.community_count,
                    denied_entity_ids=frozenset(),
                    denied_relationship_ids=frozenset(),
                ),
            ),
        )
        header, arrays = _unpack_payload(payload)
        names = [str(spec[0]) for spec in header["arrays"]]
        assert EDGE_EVIDENCE_CLASS_ARRAY not in names
        # Specs and payload arrays must stay aligned, or every array after the
        # removed one reads from the wrong offset.
        assert len(arrays) == len(names)
        assert "edge_valid_to" in names
