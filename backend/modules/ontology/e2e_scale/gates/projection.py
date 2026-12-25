"""Projection freshness checks for ontology E2E scale gates."""

from __future__ import annotations

from typing import Any


def audit_warning_failures(finding: dict[str, Any]) -> list[str]:
    if finding.get("code") != "mapping_materialization_failed_rows":
        return []
    failed_rows = int(finding.get("failed_rows") or 0)
    if failed_rows <= 0:
        return []
    return [
        "ontology mapping materialization has "
        f"{failed_rows} failed source row(s)"
    ]


def network_projection_quality_failures(audit: dict[str, Any]) -> list[str]:
    projection = dict(audit.get("network_projection") or {})
    if not projection:
        return []

    failures: list[str] = []
    status = str(projection.get("status") or "")
    if status and status != "fresh":
        failures.append(f"network projection audit status is {status!r}, expected 'fresh'")

    projected_edges = projection.get("edge_count")
    eligible_edges = projection.get("projection_relationship_count")
    if projected_edges is not None and eligible_edges is not None:
        projected = int(projected_edges)
        eligible = int(eligible_edges)
        if projected != eligible:
            failures.append(
                "network projection edge count "
                f"{projected} != eligible relationship count {eligible}"
            )
    coverage = dict(projection.get("node_coverage") or {})
    totals = dict(coverage.get("totals") or {})
    missing_eligible = int(totals.get("missing_eligible_nodes") or 0)
    if status == "fresh" and missing_eligible:
        failures.append(
            "network projection is missing "
            f"{missing_eligible} eligible active node(s)"
        )
    projected_excluded = int(totals.get("projected_excluded_nodes") or 0)
    if projected_excluded:
        failures.append(
            "network projection contains "
            f"{projected_excluded} policy-excluded node(s)"
        )
    edge_integrity = dict(projection.get("edge_integrity") or {})
    edge_integrity_checks = (
        ("missing_source_node_edges", "source endpoint without a projected node"),
        ("missing_target_node_edges", "target endpoint without a projected node"),
        ("missing_endpoint_edges", "edge endpoint without an entity"),
        ("archived_endpoint_edges", "edge endpoint archived after revision mapping"),
        ("cross_scope_endpoint_edges", "cross-project or cross-tenant edge endpoint"),
        ("policy_excluded_endpoint_edges", "policy-excluded edge endpoint"),
        ("self_loop_edges", "self-loop edge after revision mapping"),
    )
    for key, label in edge_integrity_checks:
        count = int(edge_integrity.get(key) or 0)
        if count:
            failures.append(f"network projection contains {count} {label}(s)")
    return failures


__all__ = ["audit_warning_failures", "network_projection_quality_failures"]
