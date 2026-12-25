"""Network projection finding coverage for ontology path audits."""

from __future__ import annotations

import pytest

from backend.modules.ontology.e2e_path_audit import _add_network_findings


@pytest.mark.parametrize("status", ["missing", "stale"])
def test_network_projection_freshness_findings_are_gate_errors(status: str) -> None:
    findings: list[dict] = []

    _add_network_findings(
        findings,
        {
            "status": status,
            "edge_count": 0,
            "projection_relationship_count": 0,
            "node_coverage": {
                "totals": {
                    "missing_eligible_nodes": 0,
                    "projected_excluded_nodes": 0,
                    "projected_nodes": 0,
                }
            },
            "node_integrity": {},
            "edge_integrity": {},
        },
    )

    assert findings == [
        {
            "severity": "error",
            "code": "network_projection_not_fresh",
            "message": "Network projection is missing or stale for the active graph state.",
            "status": status,
        }
    ]


def test_network_projection_revision_mismatch_is_gate_error() -> None:
    findings: list[dict] = []

    _add_network_findings(
        findings,
        {
            "status": "fresh",
            "active_entity_graph_revision_id": "active-revision",
            "projection_active_entity_graph_revision_id": "stored-revision",
            "source_revision_manifest_id": "stored-revision",
            "edge_count": 0,
            "node_count": 0,
            "projection_relationship_count": 0,
            "node_coverage": {
                "totals": {
                    "missing_eligible_nodes": 0,
                    "projected_excluded_nodes": 0,
                    "projected_nodes": 0,
                }
            },
            "node_integrity": {},
            "edge_integrity": {},
        },
    )

    assert findings == [
        {
            "severity": "error",
            "code": "network_projection_revision_mismatch",
            "message": (
                "Fresh network projection metadata does not match the active "
                "entity graph revision."
            ),
            "active_entity_graph_revision_id": "active-revision",
            "projection_active_entity_graph_revision_id": "stored-revision",
            "source_revision_manifest_id": "stored-revision",
        }
    ]


def test_network_projection_node_count_mismatch_is_gate_error() -> None:
    findings: list[dict] = []

    _add_network_findings(
        findings,
        {
            "status": "fresh",
            "active_entity_graph_revision_id": "active-revision",
            "projection_active_entity_graph_revision_id": "active-revision",
            "node_count": 3,
            "edge_count": 0,
            "projection_relationship_count": 0,
            "node_coverage": {
                "totals": {
                    "missing_eligible_nodes": 0,
                    "projected_excluded_nodes": 0,
                    "projected_nodes": 2,
                }
            },
            "node_integrity": {},
            "edge_integrity": {},
        },
    )

    assert findings == [
        {
            "severity": "error",
            "code": "network_projection_node_count_mismatch",
            "message": (
                "Fresh network projection metadata node count does not match "
                "valid projected node coverage."
            ),
            "stored_node_count": 3,
            "covered_projected_nodes": 2,
        }
    ]


def test_network_projection_node_integrity_failure_is_gate_error() -> None:
    findings: list[dict] = []

    _add_network_findings(
        findings,
        {
            "status": "fresh",
            "active_entity_graph_revision_id": "active-revision",
            "projection_active_entity_graph_revision_id": "active-revision",
            "node_count": 4,
            "edge_count": 0,
            "projection_relationship_count": 0,
            "node_coverage": {
                "totals": {
                    "missing_eligible_nodes": 0,
                    "projected_excluded_nodes": 0,
                    "projected_nodes": 4,
                }
            },
            "node_integrity": {
                "missing_endpoint_nodes": 1,
                "archived_endpoint_nodes": 1,
                "cross_scope_endpoint_nodes": 0,
                "policy_excluded_endpoint_nodes": 1,
            },
            "edge_integrity": {},
        },
    )

    assert findings == [
        {
            "severity": "error",
            "code": "network_projection_node_integrity_failed",
            "message": (
                "Network projection contains materialized nodes that are not "
                "active eligible entities in the current project scope."
            ),
            "checks": {
                "missing_endpoint_nodes": 1,
                "archived_endpoint_nodes": 1,
                "policy_excluded_endpoint_nodes": 1,
            },
        }
    ]
