from backend.modules.ontology.e2e_path_audit.projection.network import (
    _node_coverage_fast_path_is_exact,
)


def test_node_coverage_can_certify_empty_edge_integrity_fast_path() -> None:
    assert (
        _node_coverage_fast_path_is_exact(
            {
                "projected_edges": 0,
                "self_loop_edges": 0,
            },
            node_coverage={
                "totals": {
                    "projected_nodes": 10,
                    "projected_excluded_nodes": 0,
                },
            },
            projection_node_count=10,
            projection_edge_count=0,
        )
        is True
    )


def test_node_coverage_cannot_certify_non_empty_edge_endpoints() -> None:
    assert (
        _node_coverage_fast_path_is_exact(
            {
                "projected_edges": 20,
                "self_loop_edges": 0,
            },
            node_coverage={
                "totals": {
                    "projected_nodes": 10,
                    "projected_excluded_nodes": 0,
                },
            },
            projection_node_count=10,
            projection_edge_count=20,
        )
        is False
    )


def test_node_coverage_fast_path_requires_complete_valid_projection_nodes() -> None:
    assert (
        _node_coverage_fast_path_is_exact(
            {
                "projected_edges": 0,
                "self_loop_edges": 0,
            },
            node_coverage={
                "totals": {
                    "projected_nodes": 9,
                    "projected_excluded_nodes": 0,
                },
            },
            projection_node_count=10,
            projection_edge_count=0,
        )
        is False
    )
    assert (
        _node_coverage_fast_path_is_exact(
            {
                "projected_edges": 0,
                "self_loop_edges": 0,
            },
            node_coverage={
                "totals": {
                    "projected_nodes": 10,
                    "projected_excluded_nodes": 1,
                },
            },
            projection_node_count=10,
            projection_edge_count=0,
        )
        is False
    )
    assert (
        _node_coverage_fast_path_is_exact(
            {
                "projected_edges": 0,
                "self_loop_edges": 0,
            },
            node_coverage={
                "totals": {
                    "projected_nodes": 10,
                    "projected_excluded_nodes": 0,
                },
            },
            projection_node_count=10,
            projection_edge_count=1,
        )
        is False
    )
    assert (
        _node_coverage_fast_path_is_exact(
            {
                "projected_edges": 0,
                "self_loop_edges": 1,
            },
            node_coverage={
                "totals": {
                    "projected_nodes": 10,
                    "projected_excluded_nodes": 0,
                },
            },
            projection_node_count=10,
            projection_edge_count=0,
        )
        is False
    )
