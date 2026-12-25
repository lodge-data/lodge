"""Sparse caller analytics preserve directed graph centrality semantics."""

import random

import networkx as nx
import pytest

from backend.core.network.graph.analysis import compute_centralities
from backend.core.network.projections.viewer_analysis import analyze_visible_graph


@pytest.mark.parametrize("size", [0, 1, 2, 8, 101, 1001])
def test_sparse_metrics_match_networkx_exact_and_seeded_sampled_graphs(size):
    nodes = [str(i) for i in range(size)]
    randomizer = random.Random(7)
    edges = [(a, b) for a in nodes for b in randomizer.sample(nodes, min(size, 4))]
    graph = nx.DiGraph()
    graph.add_nodes_from(sorted(nodes))
    graph.add_edges_from(edges)
    expected = compute_centralities(graph)
    actual = analyze_visible_graph(nodes, edges)
    for node in nodes:
        for field in ("degree", "pagerank", "betweenness"):
            assert actual.metrics[node][field] == pytest.approx(expected[node][field], abs=1e-6)
    assert sum(row["size"] for row in actual.communities) == size


def test_sparse_parallel_degrees_and_isolates_keep_each_record():
    actual = analyze_visible_graph(["a", "b", "c"], [("a", "b"), ("a", "b"), ("a", "a")])
    assert actual.metrics["a"]["degree"] == 4
    assert actual.metrics["b"]["degree"] == 2
    assert actual.metrics["c"]["degree"] == 0
    assert actual.in_degree["a"] == 1
    assert actual.out_degree["a"] == 3
    assert sum(row["size"] for row in actual.communities) == 3


def test_counting_skips_all_centrality_work_and_partitions_are_repeatable(monkeypatch):
    from backend.core.network.projections import sparse_analysis

    monkeypatch.setattr(
        sparse_analysis, "_brandes_source", lambda *_: pytest.fail("centrality work")
    )
    nodes, edges = ["a", "b", "c"], [("a", "b"), ("b", "c")]
    first = analyze_visible_graph(nodes, edges, include_centralities=False)
    second = analyze_visible_graph(reversed(nodes), reversed(edges), include_centralities=False)
    assert first.communities == second.communities
    assert dict(first.metrics) == dict(second.metrics)


def test_nonconverging_rank_fails_instead_of_publishing_invented_values(monkeypatch):
    from backend.core.network.projections import sparse_analysis

    monkeypatch.setattr(
        sparse_analysis.np, "abs", lambda values: sparse_analysis.np.ones_like(values)
    )
    with pytest.raises(ValueError, match="did not converge"):
        analyze_visible_graph(["a", "b"], [("a", "b")])
