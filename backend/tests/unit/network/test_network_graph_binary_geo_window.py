"""Regressions for the geographic window path: cache identity and node-first selection."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlalchemy import text
from sqlmodel import Session, col, select, update

from backend.core.network.projections import materialize_network_graph_projection
from backend.core.network.projections.binary import cache as binary_cache
from backend.core.network.projections.binary import constants as binary_constants
from backend.core.network.projections.binary.cache import (
    ensure_network_graph_binary_window_artifact,
)
from backend.core.network.projections.binary.keys import (
    _window_artifact_cache_key,
    _window_memory_cache_key,
)
from backend.core.network.projections.windows.loader_geo import load_geo_projected_graph_tile
from backend.core.network.projections.windows.space import SPACE_LNGLAT, SPACE_PROJECTION
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.projects.projects import Project
from backend.models.workspaces.network_graph_projections import (
    NetworkGraphProjection,
    NetworkGraphProjectionNode,
)
from backend.modules.object_storage.base import ObjectNotFoundError
from backend.tests.support.geo_seed_helpers import bind_facility_type, placed_geo_position

pytestmark = pytest.mark.unit

# Huntsville and Seattle: far enough apart that a viewport over one cannot
# possibly contain the other, which is the whole point of the bbox key.
_HUNTSVILLE = (-86.586, 34.730)
_SEATTLE = (-122.335, 47.608)
_HUNTSVILLE_BBOX = (-87.0, 34.0, -86.0, 35.5)
_SEATTLE_BBOX = (-123.0, 47.0, -122.0, 48.0)


class _CountingStorage:
    """Object storage that records every write, so a cache miss is visible."""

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
def _storage(monkeypatch: pytest.MonkeyPatch) -> _CountingStorage:
    backend = _CountingStorage()
    monkeypatch.setattr(binary_cache, "get_object_storage", lambda: backend)
    binary_constants._WINDOW_PAYLOAD_MEMORY_CACHE.clear()
    return backend


def _entity(project: Project, name: str, entity_type: str = "facility") -> Entity:
    return Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type=entity_type,
        canonical_name=name,
        mention_count=5,
    )


def _place(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    positions: dict[uuid.UUID, tuple[float, float]],
) -> None:
    """Write geographic coordinates onto projected nodes and the projection.

    Stands in for the placement pass: this test is about how the window path
    READS placement, not about how placement is resolved.
    """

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
    session.refresh(projection)


def _seed_two_city_graph(
    session: Session,
    project: Project,
) -> tuple[NetworkGraphProjection, Entity, Entity]:
    """One facility in each city, joined by a single supply relationship.

    A third facility is projected but never placed, so ``geo_node_count`` is
    strictly below ``node_count``. That is the ordinary state of a real
    project -- something always fails to geocode -- and it is the state the
    old freshness predicates could never satisfy.
    """

    bind_facility_type(session, project)
    south = _entity(project, "Huntsville Plant")
    north = _entity(project, "Seattle Depot")
    unplaced = _entity(project, "Unlocated Supplier")
    session.add_all([south, north, unplaced])
    session.flush()
    # The SIDECAR, not just the projected nodes. A geographic read re-applies
    # placement from these rows, so a fixture that wrote coordinates straight
    # onto the nodes would have them cleared out from under it the first time
    # a window was read -- which is the whole point of that call.
    session.add_all(
        [
            placed_geo_position(project, south, lon=_HUNTSVILLE[0], lat=_HUNTSVILLE[1]),
            placed_geo_position(project, north, lon=_SEATTLE[0], lat=_SEATTLE[1]),
        ]
    )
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
    _place(
        session,
        projection=projection,
        positions={south.id: _HUNTSVILLE, north.id: _SEATTLE},
    )
    return projection, south, north


def _forget_prewarmed_artifacts(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    storage: "_CountingStorage",
) -> None:
    """Start each assertion from an empty cache.

    Materialization prewarms overview/ids/slim/window artifacts, so a test
    that counted writes from process start would be counting the prewarm, not
    the request under test.
    """

    session.execute(
        update(NetworkGraphProjection)
        .where(col(NetworkGraphProjection.id) == projection.id)
        .values(metadata_json={})
    )
    session.commit()
    session.refresh(projection)
    storage.put_keys.clear()
    storage.deleted_keys.clear()
    binary_constants._WINDOW_PAYLOAD_MEMORY_CACHE.clear()


def _geo_window(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    bbox: tuple[float, float, float, float],
) -> tuple[bytes, dict[str, Any]]:
    return ensure_network_graph_binary_window_artifact(
        session,
        projection=projection,
        max_nodes=64,
        max_edges=256,
        space=SPACE_LNGLAT,
        bbox=bbox,
    )


def test_second_identical_lnglat_request_writes_nothing(
    db_session: Session,
    project: Project,
    storage: _CountingStorage,
) -> None:
    """The finding-8 regression.

    Every artifact predicate used to assert ``node_count == node_count``. A
    geographic artifact packs only placed nodes, so with a single unplaceable
    entity present that assertion can never hold and the cache rebuilds,
    uploads and UPDATEs on every request while reporting itself as warm.
    """

    projection, _south, _north = _seed_two_city_graph(db_session, project)
    _forget_prewarmed_artifacts(db_session, projection=projection, storage=storage)
    assert projection.geo_node_count < projection.node_count

    _geo_window(db_session, projection=projection, bbox=_HUNTSVILLE_BBOX)
    assert len(storage.put_keys) == 1

    # Clear the in-process payload cache so the second request has to go
    # through the freshness predicate and object storage, which is where the
    # bug lived.
    binary_constants._WINDOW_PAYLOAD_MEMORY_CACHE.clear()
    _geo_window(db_session, projection=projection, bbox=_HUNTSVILLE_BBOX)
    assert len(storage.put_keys) == 1


def test_a_different_viewport_is_a_different_artifact(
    db_session: Session,
    project: Project,
    storage: _CountingStorage,
) -> None:
    """The finding-5 regression: without the bbox in the key, Seattle serves Alabama."""

    projection, south, north = _seed_two_city_graph(db_session, project)
    _forget_prewarmed_artifacts(db_session, projection=projection, storage=storage)

    _, huntsville_artifact = _geo_window(db_session, projection=projection, bbox=_HUNTSVILLE_BBOX)
    binary_constants._WINDOW_PAYLOAD_MEMORY_CACHE.clear()
    _, seattle_artifact = _geo_window(db_session, projection=projection, bbox=_SEATTLE_BBOX)

    assert len(storage.put_keys) == 2
    assert huntsville_artifact["blob_key"] != seattle_artifact["blob_key"]
    assert huntsville_artifact["bbox_token"] != seattle_artifact["bbox_token"]
    assert huntsville_artifact["in_bbox_placed_count"] == 1
    assert seattle_artifact["in_bbox_placed_count"] == 1

    window = load_geo_projected_graph_tile(
        db_session,
        projection=projection,
        bbox=_HUNTSVILLE_BBOX,
        max_nodes=64,
        max_edges=256,
    )
    in_view = {node[0] for node in window.nodes if node[12] == 1}
    assert in_view == {str(south.id)}
    assert str(north.id) not in in_view


def test_edge_leaving_the_viewport_renders_with_its_far_endpoint(
    db_session: Session,
    project: Project,
) -> None:
    """The finding-9 regression.

    A both-endpoints select returns nothing here: the only edge has one end in
    Alabama and one in Washington. Zooming into a town whose supply lines all
    leave the region is the ordinary case on a map, not the edge case.
    """

    projection, south, north = _seed_two_city_graph(db_session, project)

    window = load_geo_projected_graph_tile(
        db_session,
        projection=projection,
        bbox=_HUNTSVILLE_BBOX,
        max_nodes=64,
        max_edges=256,
    )

    assert len(window.edges) == 1
    edge = window.edges[0]
    assert {edge[1], edge[2]} == {str(south.id), str(north.id)}
    # The far endpoint is hydrated, at its real position, flagged as context.
    hydrated = {node[0]: node for node in window.nodes}
    assert str(north.id) in hydrated
    assert hydrated[str(north.id)][9] == pytest.approx(_SEATTLE[0])
    assert hydrated[str(north.id)][10] == pytest.approx(_SEATTLE[1])
    assert hydrated[str(north.id)][12] == 0
    assert hydrated[str(south.id)][12] == 1


def test_antimeridian_viewport_reads_as_one_wrapped_predicate(
    db_session: Session,
    project: Project,
) -> None:
    """A 170E to 170W viewport selects the Pacific, not everything except it."""

    west = _entity(project, "Suva Yard")
    east = _entity(project, "Apia Yard")
    outside = _entity(project, "Nairobi Yard")
    db_session.add_all([west, east, outside])
    db_session.flush()
    db_session.add(
        EntityRelationship(
            tenant_id=project.tenant_id,
            project_id=project.id,
            from_entity_id=west.id,
            to_entity_id=east.id,
            relationship_type="supplies",
            properties={},
        )
    )
    db_session.commit()
    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    db_session.commit()
    _place(
        db_session,
        projection=projection,
        positions={
            west.id: (178.44, -18.14),
            east.id: (-171.76, -13.83),
            outside.id: (36.82, -1.29),
        },
    )

    window = load_geo_projected_graph_tile(
        db_session,
        projection=projection,
        bbox=(170.0, -25.0, -170.0, -5.0),
        max_nodes=64,
        max_edges=256,
    )

    selected = {node[0] for node in window.nodes}
    assert selected == {str(west.id), str(east.id)}
    assert str(outside.id) not in selected


def test_relational_window_keys_are_byte_identical(
    db_session: Session,
    project: Project,
) -> None:
    """Warm relational artifacts are addressed by these strings; they must not move."""

    assert (
        _window_artifact_cache_key(max_nodes=500, max_edges=6000, include_labels=False)
        == "slim:500:6000"
    )
    assert (
        _window_artifact_cache_key(
            max_nodes=500,
            max_edges=6000,
            include_labels=False,
            space=SPACE_PROJECTION,
        )
        == "slim:500:6000"
    )
    geographic = _window_artifact_cache_key(
        max_nodes=500,
        max_edges=6000,
        include_labels=False,
        space=SPACE_LNGLAT,
        bbox=_HUNTSVILLE_BBOX,
    )
    assert geographic.startswith("slim:500:6000:lnglat:")
    assert geographic != _window_artifact_cache_key(
        max_nodes=500,
        max_edges=6000,
        include_labels=False,
        space=SPACE_LNGLAT,
        bbox=_SEATTLE_BBOX,
    )


def test_memory_cache_key_separates_spaces_and_formats(
    db_session: Session,
    project: Project,
) -> None:
    projection, _south, _north = _seed_two_city_graph(db_session, project)

    relational = _window_memory_cache_key(
        projection, exclusion_token="", max_nodes=500, max_edges=6000, include_labels=False
    )
    geographic = _window_memory_cache_key(
        projection,
        exclusion_token="",
        max_nodes=500,
        max_edges=6000,
        include_labels=False,
        space=SPACE_LNGLAT,
        bbox=_HUNTSVILLE_BBOX,
    )
    assert relational != geographic
    # The format token is in the key, so a bump cannot replay old bytes out of
    # a long-lived process.
    assert relational.startswith(binary_constants.NETWORK_GRAPH_BINARY_FORMAT)
    assert projection.geo_placement_signature in geographic


def test_window_metadata_is_bounded_and_evicted_blobs_are_deleted(
    db_session: Session,
    project: Project,
    storage: _CountingStorage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Viewport-keyed entries are unbounded by nature, so the dict is capped."""

    monkeypatch.setattr(binary_cache, "_WINDOW_METADATA_MAX_ENTRIES", 3)
    projection, _south, _north = _seed_two_city_graph(db_session, project)
    _forget_prewarmed_artifacts(db_session, projection=projection, storage=storage)

    for index in range(5):
        binary_constants._WINDOW_PAYLOAD_MEMORY_CACHE.clear()
        offset = index * 0.5
        _geo_window(
            db_session,
            projection=projection,
            bbox=(-87.0 - offset, 34.0, -86.0 - offset, 35.5),
        )

    # The evicted blobs are deleted on COMMIT, not inside the window where the
    # projection row is locked: a remote delete there blocks every other pane
    # on the project. See ``_delete_superseded_blobs_after_commit``.
    assert storage.deleted_keys == []
    db_session.commit()

    stored = db_session.exec(
        select(col(NetworkGraphProjection.metadata_json)).where(
            col(NetworkGraphProjection.id) == projection.id
        )
    ).one()
    windows = stored[binary_constants.NETWORK_GRAPH_BINARY_WINDOW_METADATA_KEY]
    assert len(windows) == 3
    assert len(storage.deleted_keys) == 2
    live_keys = {entry["blob_key"] for entry in windows.values()}
    assert live_keys.isdisjoint(storage.deleted_keys)


def test_filters_join_window_identity_and_select_rows(
    db_session: Session,
    project: Project,
    storage: _CountingStorage,
) -> None:
    """A filtered geographic window packs only matching rows under its own key.

    Both dimensions matter: an entity-type filter must change the ROWS (the
    non-matching type disappears), and it must change the KEY (the unfiltered
    artifact stays warm beside it instead of being overwritten or served).
    """

    from backend.core.network.projections.binary.builders_geo_window import (
        build_network_graph_binary_geo_window,
    )
    from backend.core.network.projections.binary.window_filters import GeoWindowFilters

    projection, south, _north = _seed_two_city_graph(db_session, project)
    depot = _entity(project, "Huntsville Yard", entity_type="yard")
    db_session.add(depot)
    db_session.flush()
    db_session.add(
        placed_geo_position(project, depot, lon=_HUNTSVILLE[0] + 0.1, lat=_HUNTSVILLE[1])
    )
    db_session.commit()
    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    db_session.commit()
    _place(
        db_session,
        projection=projection,
        positions={
            south.id: _HUNTSVILLE,
            depot.id: (_HUNTSVILLE[0] + 0.1, _HUNTSVILLE[1]),
        },
    )
    _forget_prewarmed_artifacts(db_session, projection=projection, storage=storage)

    _data, unfiltered = build_network_graph_binary_geo_window(
        db_session,
        projection=projection,
        max_nodes=64,
        max_edges=256,
        bbox=_HUNTSVILLE_BBOX,
    )
    filters = GeoWindowFilters(entity_types=("yard",))
    _data, filtered = build_network_graph_binary_geo_window(
        db_session,
        projection=projection,
        max_nodes=64,
        max_edges=256,
        bbox=_HUNTSVILLE_BBOX,
        filters=filters,
    )

    # Unfiltered: both Huntsville nodes in view, plus the Seattle far
    # endpoint hydrated as context for the supply edge.
    assert unfiltered["node_count"] == 3
    assert filtered["node_count"] == 1
    assert "filters_token" not in unfiltered
    assert filtered["filters_token"] == filters.cache_token()
    assert filtered["blob_key"] != unfiltered["blob_key"]
    assert _window_artifact_cache_key(
        max_nodes=64,
        max_edges=256,
        include_labels=False,
        space=SPACE_LNGLAT,
        bbox=_HUNTSVILLE_BBOX,
        filters=filters,
    ) != _window_artifact_cache_key(
        max_nodes=64,
        max_edges=256,
        include_labels=False,
        space=SPACE_LNGLAT,
        bbox=_HUNTSVILLE_BBOX,
    )


def test_geo_filter_ids_stay_in_a_server_side_relation(
    db_session: Session,
    project: Project,
) -> None:
    """A projection-wide filter result never becomes a Python UUID set."""

    from backend.core.network.projections.binary.builders_geo_window import (
        _geo_filtered_entity_ids,
    )
    from backend.core.network.projections.binary.queries import (
        _geo_projection_window_nodes_sql,
    )
    from backend.core.network.projections.binary.window_filters import GeoWindowFilters

    projection, south, _north = _seed_two_city_graph(db_session, project)
    relation = _geo_filtered_entity_ids(
        db_session,
        projection=projection,
        filters=GeoWindowFilters(entity_types=("facility",)),
    )

    assert relation is not None
    relation_ids = set(
        db_session.execute(text(f"SELECT entity_id FROM pg_temp.{relation.name}")).scalars()
    )
    assert south.id in relation_ids
    assert len(relation_ids) == 2
    assert "uuid[]" not in str(
        _geo_projection_window_nodes_sql(wrapped=False, filter_relation=relation.name)
    )


def test_property_filtered_window_reuses_canonical_clause_semantics(
    db_session: Session,
    project: Project,
    storage: _CountingStorage,
) -> None:
    """A ``prop`` filter selects by typed sidecar rows; no match is an empty map."""

    from backend.core.network.projections.binary.builders_geo_window import (
        build_network_graph_binary_geo_window,
    )
    from backend.core.network.projections.binary.window_filters import GeoWindowFilters
    from backend.models.knowledge.ontology_property_values import OntologyPropertyValue

    projection, south, _north = _seed_two_city_graph(db_session, project)
    db_session.add(
        OntologyPropertyValue(
            tenant_id=project.tenant_id,
            project_id=project.id,
            target_kind="entity",
            entity_id=south.id,
            property_name="tier",
            value_type="string",
            raw_text="gold",
            value_text="gold",
        )
    )
    db_session.commit()
    _forget_prewarmed_artifacts(db_session, projection=projection, storage=storage)

    _data, matched = build_network_graph_binary_geo_window(
        db_session,
        projection=projection,
        max_nodes=64,
        max_edges=256,
        bbox=_HUNTSVILLE_BBOX,
        filters=GeoWindowFilters(prop=("tier:eq:gold",)),
    )
    _data, unmatched = build_network_graph_binary_geo_window(
        db_session,
        projection=projection,
        max_nodes=64,
        max_edges=256,
        bbox=_HUNTSVILLE_BBOX,
        filters=GeoWindowFilters(prop=("tier:eq:silver",)),
    )

    assert matched["node_count"] == 1
    assert unmatched["node_count"] == 0
    assert matched["blob_key"] != unmatched["blob_key"]


def test_unfiltered_window_keys_ignore_the_filters_argument_entirely(
    db_session: Session,
    project: Project,
) -> None:
    """``filters=None`` keys byte-identically to the pre-filter form."""

    legacy = _window_artifact_cache_key(
        max_nodes=64,
        max_edges=256,
        include_labels=False,
        space=SPACE_LNGLAT,
        bbox=_HUNTSVILLE_BBOX,
    )
    assert (
        _window_artifact_cache_key(
            max_nodes=64,
            max_edges=256,
            include_labels=False,
            space=SPACE_LNGLAT,
            bbox=_HUNTSVILLE_BBOX,
            filters=None,
        )
        == legacy
    )
    assert ":flt-" not in legacy


def test_center_scoped_window_packs_only_related_entities(
    db_session: Session,
    project: Project,
    storage: _CountingStorage,
) -> None:
    """center_entity_ids keeps the centers' relationship neighbourhood only,
    and multiple centers union their neighbourhoods."""

    from backend.core.network.projections.binary.builders_geo_window import (
        build_network_graph_binary_geo_window,
    )
    from backend.core.network.projections.binary.window_filters import GeoWindowFilters

    projection, south, north = _seed_two_city_graph(db_session, project)
    loner = _entity(project, "Huntsville Loner")
    db_session.add(loner)
    db_session.flush()
    db_session.add(
        placed_geo_position(project, loner, lon=_HUNTSVILLE[0] + 0.2, lat=_HUNTSVILLE[1])
    )
    db_session.commit()
    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    db_session.commit()
    _place(
        db_session,
        projection=projection,
        positions={
            south.id: _HUNTSVILLE,
            north.id: _SEATTLE,
            loner.id: (_HUNTSVILLE[0] + 0.2, _HUNTSVILLE[1]),
        },
    )
    _forget_prewarmed_artifacts(db_session, projection=projection, storage=storage)

    _data, scoped = build_network_graph_binary_geo_window(
        db_session,
        projection=projection,
        max_nodes=64,
        max_edges=256,
        bbox=_HUNTSVILLE_BBOX,
        filters=GeoWindowFilters(center_entity_ids=(str(north.id),), hops=1),
    )
    _data, unscoped = build_network_graph_binary_geo_window(
        db_session,
        projection=projection,
        max_nodes=64,
        max_edges=256,
        bbox=_HUNTSVILLE_BBOX,
    )
    _data, multi = build_network_graph_binary_geo_window(
        db_session,
        projection=projection,
        max_nodes=64,
        max_edges=256,
        bbox=_HUNTSVILLE_BBOX,
        filters=GeoWindowFilters(center_entity_ids=(str(north.id), str(loner.id)), hops=1),
    )

    _data, alone = build_network_graph_binary_geo_window(
        db_session,
        projection=projection,
        max_nodes=64,
        max_edges=256,
        bbox=_HUNTSVILLE_BBOX,
        filters=GeoWindowFilters(center_entity_ids=(str(south.id),), hops=0),
    )

    # Zero hops is the named records alone, without the depot south connects to.
    assert alone["node_count"] == 1
    # Unscoped: south + loner in view, north hydrated as context. Scoped to
    # the Seattle depot's neighbourhood: the unrelated loner disappears.
    # Two centers union: the loner comes back as its own neighbourhood.
    assert unscoped["node_count"] == 3
    assert scoped["node_count"] == 2
    assert multi["node_count"] == 3
    assert scoped["blob_key"] != unscoped["blob_key"]
    assert multi["blob_key"] != scoped["blob_key"]
