"""Physics contracts for the multilevel network graph projection layout."""

from __future__ import annotations

import math

import numpy as np
import pytest

from backend.core.network.projections.contracts import (
    _MULTILEVEL_COARSEST_NODE_LIMIT,
    _MULTILEVEL_MATCHING_ROUNDS,
    _MULTILEVEL_MAX_LEVELS,
    _MULTILEVEL_MIN_SHRINK_RATIO,
)
from backend.core.network.projections.layout.multilevel.coarsen import (
    build_hierarchy,
    canonical_edges,
    contract,
    match_level,
)
from backend.core.network.projections.layout.multilevel.components import (
    GraphLayoutStats,
    layout_graph_positions,
    small_component_iterations,
    split_components,
)
from backend.core.network.projections.layout.multilevel.engine import (
    interpolate,
    weighted_links,
)
from backend.core.network.projections.layout.packing import cluster_radius

pytestmark = pytest.mark.unit


def _chain(node_count: int, offset: int = 0) -> np.ndarray:
    return np.stack(
        [
            np.arange(offset, offset + node_count - 1),
            np.arange(offset + 1, offset + node_count),
        ],
        axis=1,
    ).astype(np.int32)


def _grid(side: int) -> tuple[int, np.ndarray]:
    """A ``side x side`` lattice: enough structure for physics to be visible."""

    index = np.arange(side * side).reshape(side, side)
    right = np.stack([index[:, :-1].ravel(), index[:, 1:].ravel()], axis=1)
    down = np.stack([index[:-1, :].ravel(), index[1:, :].ravel()], axis=1)
    return side * side, np.concatenate([right, down], axis=0).astype(np.int32)


def _hub_and_spoke(hubs: int, leaves: int) -> tuple[int, np.ndarray]:
    """The shape that stalled coarsening: many hubs, each with many leaves.

    Every leaf's heaviest neighbour is its hub, and a hub can accept exactly one
    proposal, so mutual matching folds one leaf per hub and strands the rest.
    The hubs are chained so this is a single connected component, which is how
    the real graph reaches the multilevel engine.
    """

    hub_of_leaf = np.repeat(np.arange(hubs), leaves)
    leaf = np.arange(hubs, hubs + hubs * leaves)
    spokes = np.stack([hub_of_leaf, leaf], axis=1)
    return hubs + hubs * leaves, np.concatenate([spokes, _chain(hubs)], axis=0).astype(np.int32)


def test_empty_and_single_node_graphs_are_laid_out_without_physics() -> None:
    assert layout_graph_positions(0, np.zeros((0, 2), dtype=np.int32)).shape == (0, 2)
    single = layout_graph_positions(1, np.zeros((0, 2), dtype=np.int32))
    assert single.shape == (1, 2)
    assert np.array_equal(single, np.zeros((1, 2)))


def test_isolated_nodes_are_still_placed_and_separated() -> None:
    positions = layout_graph_positions(5, np.zeros((0, 2), dtype=np.int32))

    assert positions.shape == (5, 2)
    assert np.all(np.isfinite(positions))
    assert len({tuple(row) for row in positions}) == 5


def test_layout_is_deterministic_for_the_same_graph() -> None:
    node_count, links = _grid(24)

    first = layout_graph_positions(node_count, links)
    second = layout_graph_positions(node_count, links)

    assert np.array_equal(first, second)


def test_edge_order_does_not_change_the_layout() -> None:
    """Coordinates must depend on the graph, not on the order rows came back."""

    node_count, links = _grid(18)
    shuffled = links[np.random.default_rng(5).permutation(links.shape[0])]

    assert np.array_equal(
        layout_graph_positions(node_count, links),
        layout_graph_positions(node_count, shuffled),
    )


def test_a_large_graph_takes_the_multilevel_physics_path() -> None:
    """Past the coarsest limit the graph is coarsened, not placed on a spiral."""

    node_count, links = _grid(80)
    assert node_count > 2_000
    stats = GraphLayoutStats()

    layout_graph_positions(node_count, links, stats=stats)

    assert stats.multilevel_components == 1
    assert stats.level_count >= 2
    assert stats.force_seconds > 0.0


def test_multilevel_layout_keeps_neighbours_closer_than_strangers() -> None:
    """The lattice's geometry has to survive coarsening and refinement."""

    node_count, links = _grid(60)
    positions = layout_graph_positions(node_count, links)
    grid = positions.reshape(60, 60, 2)

    adjacent = np.hypot(*(grid[:, :-1] - grid[:, 1:]).T).mean()
    across = np.hypot(*(grid[:, :30] - grid[:, 30:]).T).mean()
    assert adjacent < across


def test_coarsening_keeps_every_node_exactly_once() -> None:
    node_count, links = _grid(40)
    pairs, weights = canonical_edges(node_count, links)
    hierarchy = build_hierarchy(
        node_count,
        pairs,
        weights,
        coarsest_node_limit=50,
        max_levels=32,
        matching_rounds=_MULTILEVEL_MATCHING_ROUNDS,
        min_shrink_ratio=_MULTILEVEL_MIN_SHRINK_RATIO,
    )

    assert hierarchy.levels
    assert hierarchy.coarsest_node_count <= 50
    for level in hierarchy.levels:
        assert level.mapping.shape == (level.fine_node_count,)
        # Dense, total and surjective: every fine node lands in exactly one
        # supernode and every supernode has at least one member.
        assert int(level.mapping.min()) == 0
        assert int(level.mapping.max()) == level.coarse_node_count - 1
        assert np.unique(level.mapping).size == level.coarse_node_count
        assert level.coarse_node_count < level.fine_node_count


def test_a_hub_graph_still_coarsens_to_the_target_in_a_bounded_number_of_levels() -> None:
    """The stall: matching folds one leaf per hub, so a rung shrinks a few percent.

    A gate that accepts such a rung skips the stranded-sibling rescue, and the
    hierarchy creeps instead of halving -- 855k nodes reached a "coarsest" level
    of tens of thousands, which no simulation can converge. Every rung must
    remove at least a third of the level, so the ladder is logarithmic.
    """

    node_count, links = _hub_and_spoke(hubs=400, leaves=40)
    pairs, weights = canonical_edges(node_count, links)

    hierarchy = build_hierarchy(
        node_count,
        pairs,
        weights,
        coarsest_node_limit=_MULTILEVEL_COARSEST_NODE_LIMIT,
        max_levels=_MULTILEVEL_MAX_LEVELS,
        matching_rounds=_MULTILEVEL_MATCHING_ROUNDS,
        min_shrink_ratio=_MULTILEVEL_MIN_SHRINK_RATIO,
    )

    assert hierarchy.coarsest_node_count <= _MULTILEVEL_COARSEST_NODE_LIMIT
    assert len(hierarchy.levels) <= math.ceil(math.log2(node_count)) + 1
    for level in hierarchy.levels:
        assert level.coarse_node_count <= math.ceil(level.fine_node_count * 2 / 3)


def test_coarsening_a_hub_graph_carries_every_node_down_exactly_once() -> None:
    """Composing the rungs must be a bijection onto the original nodes."""

    node_count, links = _hub_and_spoke(hubs=120, leaves=25)
    pairs, weights = canonical_edges(node_count, links)
    hierarchy = build_hierarchy(
        node_count,
        pairs,
        weights,
        coarsest_node_limit=64,
        max_levels=_MULTILEVEL_MAX_LEVELS,
        matching_rounds=_MULTILEVEL_MATCHING_ROUNDS,
        min_shrink_ratio=_MULTILEVEL_MIN_SHRINK_RATIO,
    )

    supernode = np.arange(node_count)
    for level in hierarchy.levels:
        supernode = level.mapping[supernode]
    members = np.bincount(supernode, minlength=hierarchy.coarsest_node_count)
    assert supernode.shape == (node_count,)
    assert int(members.sum()) == node_count
    assert int(members.min()) >= 1


def test_a_hub_graph_is_laid_out_by_the_physics_at_every_level() -> None:
    """End to end on the stalling shape: it reaches the engine and lands finite."""

    node_count, links = _hub_and_spoke(hubs=200, leaves=20)
    stats = GraphLayoutStats()

    positions = layout_graph_positions(node_count, links, stats=stats)

    assert stats.multilevel_components == 1
    assert stats.level_count >= 2
    assert positions.shape == (node_count, 2)
    assert bool(np.all(np.isfinite(positions)))
    assert len({tuple(row) for row in positions}) > node_count // 2


def test_coarsening_conserves_total_edge_weight_off_the_contracted_edges() -> None:
    node_count, links = _grid(20)
    pairs, weights = canonical_edges(node_count, links)
    mapping, coarse_count = match_level(
        node_count,
        pairs,
        weights,
        np.ones(node_count, dtype=np.int64),
        rounds=_MULTILEVEL_MATCHING_ROUNDS,
        min_shrink_ratio=_MULTILEVEL_MIN_SHRINK_RATIO,
    )
    coarse_pairs, coarse_weights = contract(pairs, weights, mapping, coarse_count)

    internal = weights[mapping[pairs[:, 0]] == mapping[pairs[:, 1]]].sum()
    assert math.isclose(coarse_weights.sum() + internal, weights.sum())
    assert int(coarse_pairs.max()) < coarse_count


def test_canonical_edges_drops_self_loops_and_folds_duplicates() -> None:
    links = np.array([[0, 1], [1, 0], [0, 1], [2, 2], [1, 2]], dtype=np.int32)

    pairs, weights = canonical_edges(3, links)

    assert [tuple(pair) for pair in pairs] == [(0, 1), (1, 2)]
    assert list(weights) == [3.0, 1.0]


def test_weighted_links_repeat_heavy_edges_within_the_cap() -> None:
    pairs = np.array([[0, 1], [1, 2]], dtype=np.int32)

    repeated = weighted_links(pairs, np.array([1.0, 100.0]))

    assert repeated.shape[0] == 11
    assert (repeated[1:] == [1, 2]).all()


def test_interpolation_seeds_every_fine_node_from_its_supernode() -> None:
    node_count, links = _grid(12)
    pairs, weights = canonical_edges(node_count, links)
    hierarchy = build_hierarchy(
        node_count,
        pairs,
        weights,
        coarsest_node_limit=20,
        max_levels=32,
        matching_rounds=_MULTILEVEL_MATCHING_ROUNDS,
        min_shrink_ratio=_MULTILEVEL_MIN_SHRINK_RATIO,
    )
    level = hierarchy.levels[0]
    coarse = np.zeros((level.coarse_node_count, 2), dtype=np.float64)
    coarse[:, 0] = np.arange(level.coarse_node_count) * 1000.0

    seeds = interpolate(coarse, level)

    assert seeds.shape == (level.fine_node_count, 2)
    scale = math.sqrt(level.fine_node_count / level.coarse_node_count)
    drift = seeds[:, 0] - coarse[level.mapping, 0] * scale
    # Siblings are nudged apart, but never far enough to cross supernodes.
    assert float(np.abs(drift).max()) < 1000.0 * scale / 2.0


def test_components_stay_separated_and_packed() -> None:
    """Two unrelated clusters must not be smeared into one blob."""

    left = _chain(40)
    right = _chain(40, offset=40)
    positions = layout_graph_positions(80, np.concatenate([left, right], axis=0))

    left_center = positions[:40].mean(axis=0)
    right_center = positions[40:].mean(axis=0)
    separation = math.dist(tuple(left_center), tuple(right_center))
    spread = max(
        np.hypot(*(positions[:40] - left_center).T).max(),
        np.hypot(*(positions[40:] - right_center).T).max(),
    )
    assert separation > spread


def test_component_split_orders_largest_first_and_covers_every_node() -> None:
    links = np.concatenate([_chain(3), _chain(6, offset=3), _chain(2, offset=9)], axis=0)
    pairs, weights = canonical_edges(11, links)

    components = split_components(11, pairs, weights)

    assert [component.size for component in components] == [6, 3, 2]
    covered = np.concatenate([component.nodes for component in components])
    assert sorted(covered.tolist()) == list(range(11))
    for component in components:
        if component.pairs.size:
            assert int(component.pairs.max()) < component.size


def test_small_components_share_one_force_batch() -> None:
    links = np.concatenate([_chain(4, offset=index * 4) for index in range(50)], axis=0)
    stats = GraphLayoutStats()

    positions = layout_graph_positions(200, links, stats=stats)

    assert stats.component_count == 50
    assert stats.batched_components == 50
    assert stats.force_batches == 1
    assert np.all(np.isfinite(positions))


def test_small_component_iterations_grow_with_the_component() -> None:
    assert small_component_iterations(1) == 0
    assert small_component_iterations(4) < small_component_iterations(1_000)
    assert small_component_iterations(10_000) <= 400


def test_cluster_radius_grows_with_membership() -> None:
    assert cluster_radius(1) == cluster_radius(4) == 230.0
    assert cluster_radius(10_000) > cluster_radius(100)


def test_match_level_handles_a_component_with_no_edges() -> None:
    """``match_level`` is exported and called directly; it must not index a void."""

    mapping, coarse_count = match_level(
        4,
        np.zeros((0, 2), dtype=np.int32),
        np.zeros(0, dtype=np.float64),
        np.ones(4, dtype=np.int64),
        rounds=_MULTILEVEL_MATCHING_ROUNDS,
        min_shrink_ratio=_MULTILEVEL_MIN_SHRINK_RATIO,
    )

    assert coarse_count == 4
    assert mapping.tolist() == [0, 1, 2, 3]


def test_canonical_edges_survives_an_empty_node_space() -> None:
    pairs, weights = canonical_edges(0, np.array([[0, 1]], dtype=np.int32))

    assert pairs.shape == (0, 2)
    assert weights.shape == (0,)
