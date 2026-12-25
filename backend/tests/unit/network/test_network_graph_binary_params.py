from backend.api.network.graph_binary_params import (
    DEFAULT_BINARY_MAX_EDGES,
    DEFAULT_BINARY_MAX_NODES,
    bounded_binary_read_limits,
)


def test_ordinary_binary_read_defaults_to_bounded_window() -> None:
    assert bounded_binary_read_limits(
        overview=False,
        ids_only=False,
        max_nodes=None,
        max_edges=None,
    ) == (DEFAULT_BINARY_MAX_NODES, DEFAULT_BINARY_MAX_EDGES)


def test_ordinary_binary_read_preserves_tighter_caller_limits() -> None:
    assert bounded_binary_read_limits(
        overview=False,
        ids_only=False,
        max_nodes=5_000,
        max_edges=12_000,
    ) == (5_000, 12_000)


def test_ordinary_binary_read_clamps_oversized_caller_limits() -> None:
    assert bounded_binary_read_limits(
        overview=False,
        ids_only=False,
        max_nodes=1_000_000,
        max_edges=2_000_000,
    ) == (DEFAULT_BINARY_MAX_NODES, DEFAULT_BINARY_MAX_EDGES)


def test_overview_and_id_artifacts_keep_their_distinct_shapes() -> None:
    assert bounded_binary_read_limits(
        overview=True,
        ids_only=False,
        max_nodes=None,
        max_edges=None,
    ) == (None, None)
    assert bounded_binary_read_limits(
        overview=False,
        ids_only=True,
        max_nodes=None,
        max_edges=None,
    ) == (None, None)
