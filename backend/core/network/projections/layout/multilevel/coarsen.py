"""Contract a graph into a hierarchy of ever-smaller graphs.

Flat force-directed layout cannot converge a million-node graph inside a run
budget: global structure travels one link per iteration. Coarsening solves the
structure on a few thousand supernodes instead and then interpolates back down,
which is where the speedup comes from.

Matching is mutual-heaviest-neighbour rather than the classic sequential
heavy-edge walk: it is the same idea (contract the strongest edge you can) but
expressed as array operations, so a 900k-node level costs a couple of sorts
instead of a 900k-iteration Python loop. Every step is index-ordered, so the
hierarchy is a pure function of the edge list.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components

# Separates exact ties in the matching score without reordering real weight
# differences; see _match_scores.
_TIE_JITTER = 1e-3


@dataclass(frozen=True)
class CoarseLevel:
    """One rung: how the finer graph below folds into the coarser one above."""

    mapping: np.ndarray
    fine_node_count: int
    fine_links: np.ndarray
    fine_weights: np.ndarray
    coarse_node_count: int


@dataclass(frozen=True)
class Hierarchy:
    """The coarsest graph plus the rungs that lead back down to the original."""

    coarsest_node_count: int
    coarsest_links: np.ndarray
    coarsest_weights: np.ndarray
    levels: list[CoarseLevel]


def canonical_edges(node_count: int, links: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Fold a directed edge list into unique undirected pairs with weights.

    Self-loops carry no layout information and multi-edges are one stronger
    edge, so both collapse here once instead of in every level.
    """

    if node_count <= 0 or links.size == 0:
        return np.zeros((0, 2), dtype=np.int32), np.zeros(0, dtype=np.float64)
    source = links[:, 0].astype(np.int64, copy=False)
    target = links[:, 1].astype(np.int64, copy=False)
    keep = source != target
    low = np.minimum(source, target)[keep]
    high = np.maximum(source, target)[keep]
    if low.size == 0:
        return np.zeros((0, 2), dtype=np.int32), np.zeros(0, dtype=np.float64)
    keys = low * np.int64(node_count) + high
    unique_keys, inverse = np.unique(keys, return_inverse=True)
    weights = np.bincount(inverse, minlength=unique_keys.size).astype(np.float64)
    pairs = np.empty((unique_keys.size, 2), dtype=np.int32)
    pairs[:, 0] = unique_keys // node_count
    pairs[:, 1] = unique_keys % node_count
    return pairs, weights


def match_level(
    node_count: int,
    pairs: np.ndarray,
    weights: np.ndarray,
    sizes: np.ndarray,
    *,
    rounds: int,
    min_shrink_ratio: float,
) -> tuple[np.ndarray, int]:
    """Group nodes for the next coarser rung, as a dense ``fine -> coarse`` map.

    Two phases. Mutual heaviest-neighbour matching contracts clean pairs and is
    what a well-behaved graph needs. When that under-delivers -- a hub whose
    tens of thousands of leaves all propose to it and are all rejected, which is
    precisely the shape of the graph this engine was built for -- the stranded
    nodes are merged with each other.

    Every node in a connected component of two or more nodes has a heaviest
    neighbour, so it is either matched or stranded. Matching folds pairs, the
    rescue folds the leftovers in pairs too, and the merge graph is a forest, so
    a rung always removes at least half the nodes. That is what bounds the
    hierarchy's depth, and it is why ``min_shrink_ratio`` must stay near the 0.5
    a perfect matching would reach: a lenient gate accepts a rung that shrinks a
    few percent, skips the rescue, and never reaches the coarsest limit.
    """

    scores = _match_scores(pairs, weights, sizes)
    partner = _mutual_matching(node_count, pairs, scores, rounds=rounds)
    merges = _matched_pairs(partner)
    mapping, coarse_count = _group_labels(node_count, merges)
    if coarse_count <= node_count * min_shrink_ratio:
        return mapping, coarse_count

    best = _best_neighbour(node_count, pairs, scores)
    stranded = np.nonzero((partner < 0) & (best >= 0))[0]
    if stranded.size == 0:
        return mapping, coarse_count
    return _group_labels(
        node_count,
        np.concatenate((merges, _merge_stranded_siblings(stranded, best, mapping)), axis=0),
    )


def _merge_stranded_siblings(
    stranded: np.ndarray,
    best: np.ndarray,
    mapping: np.ndarray,
) -> np.ndarray:
    """Pair stranded nodes that propose to the same group with each other.

    A hub with tens of thousands of degree-one leaves strands every one of
    them: they all name the hub as their heaviest neighbour, the hub can accept
    exactly one, and matching stops with the level barely smaller than it
    started. Handing the leftovers to the hub instead does not help -- one per
    group is a rounding error, and letting it swallow them all collapses a
    whole level in a single rung, which is not a hierarchy.

    Merging the siblings with *each other* is the contraction that is actually
    available. Leaves of a common hub are structurally identical -- same single
    neighbour, same place on the canvas -- so folding them two at a time halves
    the stranded set per rung and keeps the ladder's scales even. Only an odd
    sibling with nobody left to pair with goes to its host, which is at most one
    node per group.
    """

    host_groups = mapping[best[stranded]].astype(np.int64, copy=False)
    order = np.lexsort((stranded, host_groups))
    ordered = stranded[order]
    ordered_groups = host_groups[order]
    leading = np.empty(order.shape[0], dtype=bool)
    leading[0] = True
    np.not_equal(ordered_groups[1:], ordered_groups[:-1], out=leading[1:])
    starts = np.flatnonzero(leading)
    group_sizes = np.diff(np.append(starts, ordered.shape[0]))
    membership = np.repeat(group_sizes, group_sizes)
    rank = np.arange(ordered.shape[0], dtype=np.int64) - np.repeat(starts, group_sizes)
    leads = rank % 2 == 0
    paired = np.flatnonzero(leads & (rank + 1 < membership))
    alone = ordered[np.flatnonzero(leads & (rank + 1 >= membership))]
    return np.concatenate(
        (
            np.column_stack((ordered[paired], ordered[paired + 1])),
            np.column_stack((alone, best[alone])),
        ),
        axis=0,
    ).astype(np.int64)


def _match_scores(pairs: np.ndarray, weights: np.ndarray, sizes: np.ndarray) -> np.ndarray:
    """Prefer heavy edges between light supernodes, as sfdp does.

    Raw edge weight alone makes one supernode the best partner for everything
    around it: it wins every proposal, is matched once, and rejects the rest,
    which is how matching stalls two rungs above the coarsest level. Dividing by
    the endpoints' weights keeps the hierarchy balanced and the ladder moving.

    The jitter is not cosmetic. On the finest level every edge weighs exactly 1
    and every supernode exactly one node, so without it every node's "heaviest
    neighbour" is simply its lowest-numbered one, mutual pairs are rare, and the
    first rung contracts 20% instead of 45% -- which at 900k nodes is several
    extra rungs at the most expensive sizes. Separating exact ties by a hash of
    the pair keeps the choice deterministic while making it independent of the
    node numbering. It is 1000x smaller than any real weight difference, so it
    never reorders edges that genuinely differ.
    """

    if pairs.shape[0] == 0:
        return np.zeros(0, dtype=np.float64)
    endpoint_mass = sizes[pairs[:, 0]].astype(np.float64) * sizes[pairs[:, 1]].astype(np.float64)
    base = weights / np.maximum(endpoint_mass, 1.0)
    return base * (1.0 + _TIE_JITTER * _pair_hash(pairs))


def _pair_hash(pairs: np.ndarray) -> np.ndarray:
    """A deterministic value in [0, 1) per undirected pair (splitmix64 finalizer)."""

    with np.errstate(over="ignore"):
        mixed = pairs[:, 0].astype(np.uint64) * np.uint64(0x9E3779B97F4A7C15) + pairs[:, 1].astype(
            np.uint64
        ) * np.uint64(0xBF58476D1CE4E5B9)
        mixed ^= mixed >> np.uint64(30)
        mixed *= np.uint64(0xBF58476D1CE4E5B9)
        mixed ^= mixed >> np.uint64(27)
        mixed *= np.uint64(0x94D049BB133111EB)
        mixed ^= mixed >> np.uint64(31)
    return (mixed >> np.uint64(11)).astype(np.float64) / float(1 << 53)


def _mutual_matching(
    node_count: int,
    pairs: np.ndarray,
    weights: np.ndarray,
    *,
    rounds: int,
) -> np.ndarray:
    partner = np.full(node_count, -1, dtype=np.int64)
    available = np.ones(node_count, dtype=bool)
    active = pairs
    active_weights = weights
    indices = np.arange(node_count, dtype=np.int64)
    for _ in range(max(1, rounds)):
        if active.shape[0] == 0:
            break
        best = _best_neighbour(node_count, active, active_weights)
        candidate = np.where(best >= 0, best, 0)
        mutual = (best >= 0) & (best[candidate] == indices)
        low_side = np.nonzero(mutual & (indices < best))[0]
        if low_side.size == 0:
            break
        high_side = best[low_side]
        partner[low_side] = high_side
        partner[high_side] = low_side
        available[low_side] = False
        available[high_side] = False
        still_open = available[active[:, 0]] & available[active[:, 1]]
        active = active[still_open]
        active_weights = active_weights[still_open]
    return partner


def _matched_pairs(partner: np.ndarray) -> np.ndarray:
    matched = np.nonzero(partner >= 0)[0]
    if matched.size == 0:
        return np.zeros((0, 2), dtype=np.int64)
    keep = matched < partner[matched]
    return np.column_stack((matched[keep], partner[matched[keep]]))


def _group_labels(node_count: int, merges: np.ndarray) -> tuple[np.ndarray, int]:
    """Dense coarse ids from the chosen merge edges, ordered by lowest member."""

    if node_count == 0:
        return np.zeros(0, dtype=np.int32), 0
    if merges.shape[0] == 0:
        return np.arange(node_count, dtype=np.int32), node_count
    data = np.ones(merges.shape[0], dtype=np.int8)
    groups = coo_matrix(
        (data, (merges[:, 0], merges[:, 1])), shape=(node_count, node_count)
    ).tocsr()
    group_count, labels = connected_components(groups, directed=False, return_labels=True)
    labels = labels.astype(np.int64, copy=False)
    # A stable sort keeps node indices ascending inside each group, so the
    # first row of each group is its lowest member: cheaper than minimum.at.
    order = np.argsort(labels, kind="stable")
    lowest = order[np.searchsorted(labels[order], np.arange(group_count, dtype=np.int64))]
    rank = np.empty(group_count, dtype=np.int64)
    rank[np.argsort(lowest, kind="stable")] = np.arange(group_count, dtype=np.int64)
    return rank[labels].astype(np.int32), int(group_count)


def contract(
    pairs: np.ndarray,
    weights: np.ndarray,
    mapping: np.ndarray,
    coarse_node_count: int,
) -> tuple[np.ndarray, np.ndarray]:
    """Project edges onto the coarse graph, summing the weight of merged pairs."""

    if pairs.shape[0] == 0 or coarse_node_count == 0:
        return np.zeros((0, 2), dtype=np.int32), np.zeros(0, dtype=np.float64)
    coarse_source = mapping[pairs[:, 0]].astype(np.int64, copy=False)
    coarse_target = mapping[pairs[:, 1]].astype(np.int64, copy=False)
    keep = coarse_source != coarse_target
    if not np.any(keep):
        return np.zeros((0, 2), dtype=np.int32), np.zeros(0, dtype=np.float64)
    low = np.minimum(coarse_source, coarse_target)[keep]
    high = np.maximum(coarse_source, coarse_target)[keep]
    keys = low * np.int64(coarse_node_count) + high
    unique_keys, inverse = np.unique(keys, return_inverse=True)
    summed = np.bincount(inverse, weights=weights[keep], minlength=unique_keys.size)
    coarse_pairs = np.empty((unique_keys.size, 2), dtype=np.int32)
    coarse_pairs[:, 0] = unique_keys // coarse_node_count
    coarse_pairs[:, 1] = unique_keys % coarse_node_count
    return coarse_pairs, summed.astype(np.float64, copy=False)


def build_hierarchy(
    node_count: int,
    pairs: np.ndarray,
    weights: np.ndarray,
    *,
    coarsest_node_limit: int,
    max_levels: int,
    matching_rounds: int,
    min_shrink_ratio: float,
) -> Hierarchy:
    """Coarsen until the graph is small enough to converge outright."""

    levels: list[CoarseLevel] = []
    current_count = node_count
    current_pairs = pairs
    current_weights = weights
    current_sizes = np.ones(node_count, dtype=np.int64)
    while (
        current_count > coarsest_node_limit
        and len(levels) < max_levels
        and current_pairs.shape[0] > 0
    ):
        mapping, coarse_count = match_level(
            current_count,
            current_pairs,
            current_weights,
            current_sizes,
            rounds=matching_rounds,
            min_shrink_ratio=min_shrink_ratio,
        )
        if coarse_count >= current_count:
            # Nothing merged: an edgeless remainder, or a shape no matching can
            # contract. More rungs would cost sorts and buy no reduction.
            break
        coarse_pairs, coarse_weights = contract(
            current_pairs, current_weights, mapping, coarse_count
        )
        coarse_sizes = np.bincount(mapping, weights=current_sizes, minlength=coarse_count).astype(
            np.int64
        )
        levels.append(
            CoarseLevel(
                mapping=mapping,
                fine_node_count=current_count,
                fine_links=current_pairs,
                fine_weights=current_weights,
                coarse_node_count=coarse_count,
            )
        )
        current_count = coarse_count
        current_pairs = coarse_pairs
        current_weights = coarse_weights
        current_sizes = coarse_sizes
    return Hierarchy(
        coarsest_node_count=current_count,
        coarsest_links=current_pairs,
        coarsest_weights=current_weights,
        levels=levels,
    )


def _best_neighbour(node_count: int, pairs: np.ndarray, weights: np.ndarray) -> np.ndarray:
    """For every node, its heaviest neighbour; ties go to the lowest index."""

    best = np.full(node_count, -1, dtype=np.int64)
    if pairs.shape[0] == 0:
        # An edgeless level has no neighbours to rank. Reached directly from
        # match_level's rescue phase and from tests; build_hierarchy's own
        # edge-count guard means production never gets here.
        return best
    source = np.concatenate((pairs[:, 0], pairs[:, 1])).astype(np.int64, copy=False)
    target = np.concatenate((pairs[:, 1], pairs[:, 0])).astype(np.int64, copy=False)
    edge_weights = np.concatenate((weights, weights))
    order = np.lexsort((target, -edge_weights, source))
    ordered_source = source[order]
    ordered_target = target[order]
    leading = np.empty(ordered_source.shape[0], dtype=bool)
    leading[0] = True
    np.not_equal(ordered_source[1:], ordered_source[:-1], out=leading[1:])
    best[ordered_source[leading]] = ordered_target[leading]
    return best


__all__ = [
    "CoarseLevel",
    "Hierarchy",
    "build_hierarchy",
    "canonical_edges",
    "contract",
    "match_level",
]
