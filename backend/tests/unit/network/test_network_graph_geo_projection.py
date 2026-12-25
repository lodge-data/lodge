"""Geography as a second coordinate space on the network projection.

Placement truth lives in ``entity_geo_positions``; the projection carries a
render read model (``geo_x`` / ``geo_y`` / ``geo_lod_rank``) plus its own
freshness signature. These tests pin the three properties that make the map
trustworthy: a node moves only when its placement moves, an unplaced node has
no coordinates at all rather than a fallback, and the geographic signature is
independent of the graph signature so a coordinate correction does not force a
full rematerialization (and, more importantly, a graph edit does not silently
pass for a fresh map).

Edge evidence classification lives in ``test_edge_evidence_class.py``.
"""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, select

from backend.core.network.projections.binary import (
    GEO_WORLD_BBOX,
    GEO_WORLD_WINDOW_MAX_EDGES,
    GEO_WORLD_WINDOW_MAX_NODES,
    NETWORK_GRAPH_BINARY_WINDOW_METADATA_KEY,
    get_network_graph_binary_window_artifact_metadata,
    window_budget_for_projection,
)
from backend.core.network.projections.binary.exclusion import projection_artifact_exclusion
from backend.core.network.projections.geo_placement import (
    apply_geo_placement,
    ensure_geo_placement_current,
    geo_placement_is_current,
)
from backend.core.network.projections.materialization import materialize_network_graph_projection
from backend.core.network.projections.signature import network_geo_placement_signature
from backend.core.network.projections.store import load_network_graph_projection
from backend.core.network.projections.windows.space import SPACE_LNGLAT
from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_geo_positions import (
    PLACEMENT_REASON_MISSING_PROPERTY,
    PLACEMENT_STATUS_MISSING,
    EntityGeoPosition,
)
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.models.workspaces.network_graph_projections import (
    NetworkGraphProjectionNode,
)
from backend.tests.support.geo_seed_helpers import (
    bind_facility_type,
    placed_geo_position,
    unplaced_geo_position,
)

pytestmark = pytest.mark.unit


def _entity(project: Project, name: str, entity_type: str) -> Entity:
    return Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type=entity_type,
        canonical_name=name,
        mention_count=2,
    )


def _relationship(project: Project, source: Entity, target: Entity) -> EntityRelationship:
    return EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=source.id,
        to_entity_id=target.id,
        relationship_type="supplies",
        review_status="accepted",
        properties={},
    )


def _placed(project: Project, entity: Entity, lon: float, lat: float):
    return placed_geo_position(project, entity, lon=lon, lat=lat)


def _unplaceable(project: Project, entity: Entity):
    return unplaced_geo_position(
        project,
        entity,
        placement_status=PLACEMENT_STATUS_MISSING,
        placement_reason=PLACEMENT_REASON_MISSING_PROPERTY,
    )


@pytest.fixture
def geo_project(db_session: Session, project: Project) -> dict[str, object]:
    """A project with one geo-bound type, two placed nodes and two that are not."""

    bind_facility_type(db_session, project)
    huntsville = _entity(project, "Huntsville Plant", "facility")
    dallas = _entity(project, "Dallas Plant", "facility")
    nowhere = _entity(project, "Unknown Plant", "facility")
    prime = _entity(project, "Prime Corp", "organization")
    db_session.add_all([huntsville, dallas, nowhere, prime])
    db_session.flush()

    db_session.add_all(
        [
            _relationship(project, huntsville, dallas),
            _relationship(project, dallas, prime),
            _placed(project, huntsville, -86.58, 34.73),
            _placed(project, dallas, -96.80, 32.78),
            _unplaceable(project, nowhere),
        ]
    )
    db_session.flush()
    return {
        "huntsville": huntsville,
        "dallas": dallas,
        "nowhere": nowhere,
        "prime": prime,
    }


def _nodes(session: Session, projection_id: uuid.UUID) -> dict[uuid.UUID, object]:
    return {
        node.entity_id: node
        for node in session.exec(
            select(NetworkGraphProjectionNode).where(
                NetworkGraphProjectionNode.projection_id == projection_id
            )
        ).all()
    }


def test_materialization_prewarms_the_whole_world_geographic_artifact(
    db_session: Session,
    project: Project,
    geo_project: dict[str, object],
) -> None:
    """A fresh projection with placed nodes already owns the map's bytes.

    The geographic pane asks for the world first, at its default node budget,
    with labels and nothing else. That exact key must be present once the
    projection is materialized, or every first read of a fresh map is a
    worker build.
    """
    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    db_session.flush()

    windows = (projection.metadata_json or {}).get(NETWORK_GRAPH_BINARY_WINDOW_METADATA_KEY) or {}
    assert len(windows) == 1
    # The pane asks at its default budget; the key clamps it to the projection.
    max_nodes, max_edges = window_budget_for_projection(
        projection,
        max_nodes=GEO_WORLD_WINDOW_MAX_NODES,
        max_edges=GEO_WORLD_WINDOW_MAX_EDGES,
    )
    world = get_network_graph_binary_window_artifact_metadata(
        projection,
        exclusion=projection_artifact_exclusion(db_session, projection=projection),
        max_nodes=max_nodes,
        max_edges=max_edges,
        include_labels=True,
        space=SPACE_LNGLAT,
        bbox=GEO_WORLD_BBOX,
    )
    assert world is not None
    assert world["node_count"] == 2


def test_materialization_places_bound_nodes_and_leaves_the_rest_uncoordinated(
    db_session: Session,
    project: Project,
    geo_project: dict[str, object],
) -> None:
    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        prewarm_binary_artifacts=False,
    )
    db_session.flush()
    nodes = _nodes(db_session, projection.id)

    huntsville = geo_project["huntsville"]
    dallas = geo_project["dallas"]
    assert nodes[huntsville.id].geo_x == pytest.approx(-86.58)
    assert nodes[huntsville.id].geo_y == pytest.approx(34.73)
    assert nodes[dallas.id].geo_x == pytest.approx(-96.80)
    # An unplaceable node and an unbound node both carry NO coordinates. There
    # is no (0, 0) fallback: a null-island cluster on a facilities map reads as
    # a real answer.
    assert nodes[geo_project["nowhere"].id].geo_x is None
    assert nodes[geo_project["prime"].id].geo_x is None

    assert projection.geo_node_count == 2
    # Bound type, no coordinate. ``prime`` is an organization and is not
    # counted, because nobody ever asked for it on the map.
    assert projection.geo_unplaceable_count == 1
    assert projection.geo_placement_signature


def test_geo_lod_rank_interleaves_across_cells(
    db_session: Session,
    project: Project,
    geo_project: dict[str, object],
) -> None:
    """A node budget buys breadth across metros, not the primes of one."""

    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        prewarm_binary_artifacts=False,
    )
    db_session.flush()
    nodes = _nodes(db_session, projection.id)

    ranks = sorted(
        [
            nodes[geo_project["huntsville"].id].geo_lod_rank,
            nodes[geo_project["dallas"].id].geo_lod_rank,
        ]
    )
    assert ranks == [0, 1]


def test_a_coordinate_correction_moves_only_the_geographic_signature(
    db_session: Session,
    project: Project,
    geo_project: dict[str, object],
) -> None:
    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        prewarm_binary_artifacts=False,
    )
    db_session.flush()
    assert geo_placement_is_current(db_session, projection=projection) is True
    assert ensure_geo_placement_current(db_session, projection=projection) is None

    graph_signature_before = projection.graph_signature
    huntsville = geo_project["huntsville"]
    position = db_session.exec(
        select(EntityGeoPosition).where(EntityGeoPosition.entity_id == huntsville.id)
    ).one()
    position.lon = -80.0
    position.lat = 40.0
    db_session.add(position)
    db_session.flush()

    assert geo_placement_is_current(db_session, projection=projection) is False
    assert ensure_geo_placement_current(db_session, projection=projection) is not None
    db_session.flush()

    nodes = _nodes(db_session, projection.id)
    db_session.refresh(nodes[huntsville.id])
    assert nodes[huntsville.id].geo_x == pytest.approx(-80.0)
    assert nodes[huntsville.id].geo_y == pytest.approx(40.0)
    assert projection.graph_signature == graph_signature_before
    assert geo_placement_is_current(db_session, projection=projection) is True


def test_unplacing_an_entity_retracts_its_coordinates(
    db_session: Session,
    project: Project,
    geo_project: dict[str, object],
) -> None:
    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        prewarm_binary_artifacts=False,
    )
    db_session.flush()

    huntsville = geo_project["huntsville"]
    position = db_session.exec(
        select(EntityGeoPosition).where(EntityGeoPosition.entity_id == huntsville.id)
    ).one()
    # An unplaced row carries neither a representative point NOR an envelope:
    # ``ck_entity_geo_position_coords`` requires all six ordinates together on
    # a ``placed`` row and all six absent otherwise, which is what lets the
    # region probe compare the envelope columns directly.
    position.placement_status = "missing"
    position.placement_reason = "missing_property"
    position.lon = None
    position.lat = None
    position.min_lon = None
    position.min_lat = None
    position.max_lon = None
    position.max_lat = None
    db_session.add(position)
    db_session.flush()

    stats = ensure_geo_placement_current(db_session, projection=projection)
    assert stats is not None
    assert stats.cleared_node_count == 1
    db_session.flush()

    nodes = _nodes(db_session, projection.id)
    db_session.refresh(nodes[huntsville.id])
    assert nodes[huntsville.id].geo_x is None
    assert projection.geo_node_count == 1
    assert projection.geo_unplaceable_count == 2


def _branch(session: Session, project: Project) -> ProjectBranch:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"branch-{uuid.uuid4().hex[:8]}",
    )
    session.add(branch)
    session.flush()
    return branch


def test_a_branch_reads_its_own_projection_not_the_newer_main_one(
    db_session: Session,
    project: Project,
    geo_project: dict[str, object],
) -> None:
    """Coordinates follow the branch that owns them, never the clock.

    ``load_network_graph_projection`` used to take the most recently updated
    projection for the project. Before geographic placement that was harmless
    (a branch projection carried Main's graph and nothing else); now the node
    rows carry ``geo_x``/``geo_y`` resolved from the PROJECTION's branch
    overlay, so "newest wins" hands a branch Main's facility coordinates the
    moment Main is rematerialized after it -- and reports them current.
    """

    branch = _branch(db_session, project)
    huntsville = geo_project["huntsville"]
    with project_branch_scope(branch.id):
        # The branch moved this facility. Same entity, branch-owned placement
        # row, which is the state a reviewer works in before merging.
        db_session.add(
            EntityGeoPosition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_id=huntsville.id,
                binding_kind="lat_lon",
                placement_status="placed",
                lon=-70.0,
                lat=42.0,
                min_lon=-70.0,
                min_lat=42.0,
                max_lon=-70.0,
                max_lat=42.0,
                source_property_names={"lat": "latitude", "lon": "longitude"},
            )
        )
        db_session.flush()
        branch_projection = materialize_network_graph_projection(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            prewarm_binary_artifacts=False,
        )
        db_session.flush()
        assert branch_projection.project_branch_id == branch.id

    # Main materializes afterwards, so Main's row is the newest in the table.
    main_projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        prewarm_binary_artifacts=False,
    )
    db_session.flush()
    assert main_projection.project_branch_id is None
    assert main_projection.id != branch_projection.id

    with project_branch_scope(branch.id):
        loaded = load_network_graph_projection(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
        )
        assert loaded is not None
        assert loaded.id == branch_projection.id
        assert _nodes(db_session, loaded.id)[huntsville.id].geo_x == pytest.approx(-70.0)

    loaded_on_main = load_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    assert loaded_on_main is not None
    assert loaded_on_main.id == main_projection.id
    # Main's map never carries the branch's unmerged coordinate.
    assert _nodes(db_session, main_projection.id)[huntsville.id].geo_x == pytest.approx(-86.58)


def test_main_never_reads_a_branch_projection(
    db_session: Session,
    project: Project,
    geo_project: dict[str, object],
) -> None:
    """A project first materialized inside a branch leaves Main with no map.

    ``missing`` is the correct answer and the recoverable one: the geographic
    route enqueues a recompute for it. Serving the branch's projection instead
    would put a facility's coordinates in front of an analyst who is not in
    that branch, which is the disclosure this lookup exists to prevent.
    """

    branch = _branch(db_session, project)
    with project_branch_scope(branch.id):
        branch_projection = materialize_network_graph_projection(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            prewarm_binary_artifacts=False,
        )
        db_session.flush()
        assert branch_projection.project_branch_id == branch.id

    assert (
        load_network_graph_projection(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
        )
        is None
    )


def test_a_branch_falls_back_to_main_and_is_told_the_map_is_not_its_own(
    db_session: Session,
    project: Project,
    geo_project: dict[str, object],
) -> None:
    """The relational pane keeps rendering; the geographic pane says stale.

    A branch with no projection of its own still gets Main's, so nothing that
    rendered before this scoping stops rendering. But those are MAIN's
    coordinates, and ``api/network/geo`` answers footprints, region-select and
    the placement report at the READER's branch -- so the freshness block has
    to say the map is not current rather than let the pane disagree with
    itself in silence.
    """

    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        prewarm_binary_artifacts=False,
    )
    db_session.flush()
    assert geo_placement_is_current(db_session, projection=projection) is True

    branch = _branch(db_session, project)
    with project_branch_scope(branch.id):
        loaded = load_network_graph_projection(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
        )
        assert loaded is not None
        assert loaded.id == projection.id
        assert geo_placement_is_current(db_session, projection=loaded) is False


def test_a_branch_that_unbinds_a_type_takes_it_off_the_branch_map(
    db_session: Session,
    project: Project,
    geo_project: dict[str, object],
) -> None:
    """The branch owns no placement rows, so only the binding can retract them.

    Clearing a ``geo_binding`` inside a branch can delete only that branch's
    own placement rows. Main's rows survive by design and come back through the
    read overlay, so unless the overlay also requires the type's binding to be
    visible, the branch keeps drawing facilities under a binding it deleted.
    """

    branch = _branch(db_session, project)
    with project_branch_scope(branch.id):
        bind_facility_type(
            db_session,
            project,
            project_branch_id=branch.id,
            geo_binding={},
        )
        projection = materialize_network_graph_projection(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            prewarm_binary_artifacts=False,
        )
        db_session.flush()
        nodes = _nodes(db_session, projection.id)
        assert nodes[geo_project["huntsville"].id].geo_x is None
        assert nodes[geo_project["dallas"].id].geo_x is None
        assert projection.geo_node_count == 0
        # Nothing is bound in this branch, so nothing is unplaceable either:
        # the facilities are simply not a geographic type here.
        assert projection.geo_unplaceable_count == 0


def test_a_branch_that_can_no_longer_parse_a_coordinate_retracts_mains_position(
    db_session: Session,
    project: Project,
    geo_project: dict[str, object],
) -> None:
    """A branch row shadows its Main row whatever the branch row SAYS.

    Editing a facility's latitude to something unreadable inside a branch
    writes a branch placement row with status ``unparsed`` and no coordinates.
    Shadowing is by identity alone, so that row must hide Main's placed row:
    filtering to ``placed`` BELOW the overlay would drop the branch row before
    the winner was picked and resurface Main's coordinate, leaving the branch
    drawing a position it just invalidated.
    """

    huntsville = geo_project["huntsville"]
    branch = _branch(db_session, project)
    with project_branch_scope(branch.id):
        db_session.add(
            EntityGeoPosition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                project_branch_id=branch.id,
                entity_id=huntsville.id,
                binding_kind="lat_lon",
                placement_status="unparsed",
                placement_reason="non_numeric",
                source_property_names={"lat": "latitude", "lon": "longitude"},
            )
        )
        db_session.flush()
        projection = materialize_network_graph_projection(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            prewarm_binary_artifacts=False,
        )
        db_session.flush()
        nodes = _nodes(db_session, projection.id)
        assert nodes[huntsville.id].geo_x is None
        assert nodes[huntsville.id].geo_y is None
        assert nodes[huntsville.id].geo_lod_rank is None
        # The facility the branch did not touch keeps Main's position.
        assert nodes[geo_project["dallas"].id].geo_x is not None
        assert projection.geo_node_count == 1


def test_the_geographic_signature_is_branch_aware(
    db_session: Session,
    project: Project,
    geo_project: dict[str, object],
) -> None:
    """Otherwise a branch's map would read as fresh against Main's placements."""

    branch = ProjectBranch(tenant_id=project.tenant_id, project_id=project.id, name="Moved plants")
    db_session.add(branch)
    db_session.flush()
    main_signature = network_geo_placement_signature(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        project_branch_id=None,
    )
    branch_signature = network_geo_placement_signature(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        project_branch_id=branch.id,
    )
    assert main_signature != branch_signature


def test_applying_placement_twice_changes_nothing_the_second_time(
    db_session: Session,
    project: Project,
    geo_project: dict[str, object],
) -> None:
    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        prewarm_binary_artifacts=False,
    )
    db_session.flush()

    first = apply_geo_placement(db_session, projection=projection)
    second = apply_geo_placement(db_session, projection=projection)
    assert first.placed_node_count == second.placed_node_count
    assert second.cleared_node_count == 0


def test_filling_an_elevation_reaches_the_projection_and_not_only_the_sidecar(
    db_session: Session,
    project: Project,
    geo_project: dict[str, object],
) -> None:
    """THE SEAM BETWEEN THE SIDECAR AND WHAT THE PANE ACTUALLY DRAWS.

    ``node_z`` rides on the projection, materialized by the placement pass, so
    the pane sees only what that pass wrote. A fill that updates
    ``entity_geo_positions.ground_elevation_m`` and does not move the placement
    signature leaves the projection carrying the old ``geo_z`` forever: a
    correctly populated sidecar under a permanently flat map, which is the one
    failure state nobody would diagnose quickly from either end -- the data is
    right there.

    What makes it work is that ``network_geo_placement_signature`` folds
    ``max(updated_at)`` over the placement rows, and the upsert bumps
    ``updated_at`` whenever a tracked column differs -- unknown-to-a-number
    being such a difference. One row is enough, because it is a max. This test
    exists so that stays true: an UPDATE that set the column without touching
    the timestamp would pass every other test in this suite.
    """

    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        prewarm_binary_artifacts=False,
    )
    db_session.flush()
    huntsville = geo_project["huntsville"]
    assert _nodes(db_session, projection.id)[huntsville.id].geo_z is None
    assert ensure_geo_placement_current(db_session, projection=projection) is None

    # The fill: the sidecar learns an elevation it did not have.
    position = db_session.exec(
        select(EntityGeoPosition).where(EntityGeoPosition.entity_id == huntsville.id)
    ).one()
    position.ground_elevation_m = 193.0
    db_session.add(position)
    db_session.flush()

    # The signature has to notice, or the pass never re-runs.
    assert geo_placement_is_current(db_session, projection=projection) is False
    assert ensure_geo_placement_current(db_session, projection=projection) is not None
    db_session.flush()

    nodes = _nodes(db_session, projection.id)
    assert nodes[huntsville.id].geo_z == pytest.approx(193.0)
    # The one that was never sampled stays unknown rather than inheriting a
    # neighbour's height or defaulting to sea level.
    assert nodes[geo_project["dallas"].id].geo_z is None


def test_main_projection_places_nodes_whose_placements_a_merged_branch_wrote(
    db_session: Session,
    project: Project,
    geo_project: dict[str, object],
) -> None:
    """A layered merge joins the branch to Main without relabelling its rows.

    Placements a branch wrote on Main entities keep the branch's label after
    the merge, and Main owns them through membership. Main's projection must
    read them, or every coordinate the merged branch recorded drops off the map.
    """

    from sqlalchemy import text

    from backend.tests.support.main_membership import create_branch, join_main

    merged = create_branch(db_session, project, "placements")
    db_session.execute(
        text(
            "UPDATE entity_geo_positions SET project_branch_id = :branch "
            "WHERE project_id = :project AND project_branch_id IS NULL"
        ),
        {"branch": merged.id, "project": project.id},
    )
    join_main(db_session, project, merged)

    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        prewarm_binary_artifacts=False,
    )
    db_session.flush()
    nodes = _nodes(db_session, projection.id)

    assert projection.project_branch_id is None
    assert nodes[geo_project["huntsville"].id].geo_x == pytest.approx(-86.58)
    assert nodes[geo_project["dallas"].id].geo_y == pytest.approx(32.78)
    assert nodes[geo_project["prime"].id].geo_x is None
