"""Read-only end-to-end ontology path audit for large projects."""

from __future__ import annotations

import time
import uuid
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.tenant_context import tenant_scope
from backend.models.projects.projects import Project
from backend.modules.ontology.active_revision_access import (
    active_entity_graph_revision_id,
    project_active_entity_graph_revision_pointer,
)
from backend.modules.ontology.e2e_path_audit.materialization_findings import (
    add_materialization_findings,
)
from backend.modules.ontology.e2e_path_audit.projection import (
    entity_projection_payload,
    materialization_payload,
    network_projection_payload,
    semantic_projection_payload,
)
from backend.modules.ontology.e2e_path_audit.projection.entities import (
    add_entity_projection_findings,
)
from backend.modules.ontology.e2e_path_audit.relationships import (
    add_relationship_findings,
    relationship_payload,
)
from backend.modules.ontology.e2e_path_audit.resolution import (
    active_revision,
    add_resolution_findings,
    add_revision_findings,
    resolution_payload,
)
from backend.modules.ontology.e2e_path_audit.summary import path_audit_summary


def collect_ontology_e2e_path_audit(
    session: Session,
    *,
    project_id: uuid.UUID | None = None,
    sample_size: int = 5,
    limit: int = 25,
    read_only: bool = True,
    statement_timeout_ms: int | None = None,
    max_stage_seconds: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Collect source, projection, resolution, and relationship audit metrics."""

    if read_only:
        session.execute(text("SET TRANSACTION READ ONLY"))
    if statement_timeout_ms is not None:
        timeout_ms = max(0, int(statement_timeout_ms))
        session.execute(text(f"SET LOCAL statement_timeout = {timeout_ms}"))
    project = _resolve_project(session, project_id)
    if project is None:
        return {"project": None, "error": "no project with active entities found"}

    with tenant_scope(project.tenant_id):
        return _collect_project_audit(
            session,
            project=project,
            sample_size=sample_size,
            limit=limit,
            max_stage_seconds=max_stage_seconds,
        )


def _collect_project_audit(
    session: Session,
    *,
    project: Project,
    sample_size: int,
    limit: int,
    max_stage_seconds: dict[str, float] | None,
) -> dict[str, Any]:
    findings: list[dict[str, Any]] = []
    stage_timings: dict[str, float] = {}
    revision = _timed(stage_timings, "active_revision", lambda: active_revision(session, project))
    projection = _timed(
        stage_timings,
        "network_projection",
        lambda: network_projection_payload(session, project, revision),
    )
    materialization = _timed(
        stage_timings,
        "materialization",
        lambda: materialization_payload(session, project, limit=limit),
    )
    entity_projection = _timed(
        stage_timings,
        "entity_projection",
        lambda: entity_projection_payload(session, project, limit=limit),
    )
    resolution = _timed(
        stage_timings,
        "resolution",
        lambda: resolution_payload(session, project, revision, limit=limit),
    )
    relationships = _timed(
        stage_timings,
        "relationships",
        lambda: relationship_payload(
            session,
            project,
            limit=limit,
            sample_size=sample_size,
        ),
    )
    semantic = _timed(
        stage_timings,
        "semantic_relationship_projection",
        lambda: semantic_projection_payload(
            session,
            project,
            limit=limit,
            relationship_contribution_summary=relationships["contributions_by_projector_and_type"],
        ),
    )

    add_revision_findings(findings, project, revision)
    add_resolution_findings(findings, resolution)
    _add_network_findings(findings, projection)
    add_materialization_findings(findings, materialization)
    add_entity_projection_findings(findings, entity_projection)
    add_relationship_findings(findings, relationships)
    _add_semantic_findings(findings, semantic)
    _add_runtime_budget_findings(
        findings,
        stage_timings=stage_timings,
        max_stage_seconds=max_stage_seconds or {},
    )
    summary = path_audit_summary(
        findings=findings,
        stage_timings=stage_timings,
        materialization=materialization,
        entity_projection=entity_projection,
        resolution=resolution,
        relationships=relationships,
        semantic=semantic,
        network_projection=projection,
    )

    return {
        "project": _project_payload(session, project),
        "gate_status": "fail" if any(row["severity"] == "error" for row in findings) else "pass",
        "summary": summary,
        "findings": findings,
        "materialization": materialization,
        "entity_projection": entity_projection,
        "resolution": resolution,
        "relationships": relationships,
        "semantic_relationship_projection": semantic,
        "network_projection": projection,
        "stage_timings_sec": stage_timings,
    }


def _timed(stage_timings: dict[str, float], stage_name: str, operation: Any) -> Any:
    started = time.perf_counter()
    try:
        return operation()
    finally:
        stage_timings[stage_name] = round(time.perf_counter() - started, 3)


def _add_runtime_budget_findings(
    findings: list[dict[str, Any]],
    *,
    stage_timings: dict[str, float],
    max_stage_seconds: dict[str, float],
) -> None:
    for stage_name, budget in sorted(max_stage_seconds.items()):
        elapsed = stage_timings.get(stage_name)
        if elapsed is None or float(elapsed) <= budget:
            continue
        findings.append(
            {
                "severity": "error",
                "code": "ontology_path_audit_stage_budget_exceeded",
                "message": (
                    f"Ontology path audit stage {stage_name} took {float(elapsed):.3f}s, "
                    f"exceeding budget {budget:.3f}s."
                ),
                "stage": stage_name,
                "elapsed_seconds": float(elapsed),
                "budget_seconds": budget,
            }
        )


def _resolve_project(session: Session, project_id: uuid.UUID | None) -> Project | None:
    if project_id is not None:
        return session.get(Project, project_id)
    row = session.execute(
        text(
            """
            SELECT project_id
            FROM entities
            WHERE archived_at IS NULL
            GROUP BY project_id
            ORDER BY count(*) DESC, project_id ASC
            LIMIT 1
            """
        )
    ).one_or_none()
    return session.get(Project, row[0]) if row is not None else None


def _project_payload(session: Session, project: Project) -> dict[str, Any]:
    active_revision_id = active_entity_graph_revision_id(session, project_id=project.id)
    project_revision_pointer = project_active_entity_graph_revision_pointer(project)
    return {
        "id": str(project.id),
        "tenant_id": str(project.tenant_id) if project.tenant_id else None,
        "name": project.name,
        "active_entity_graph_revision_id": (
            str(active_revision_id) if active_revision_id is not None else None
        ),
        "project_active_entity_graph_revision_id": (
            str(project_revision_pointer) if project_revision_pointer is not None else None
        ),
    }


def _add_network_findings(findings: list[dict[str, Any]], projection: dict[str, Any]) -> None:
    if projection["status"] != "fresh":
        findings.append(
            {
                "severity": "error",
                "code": "network_projection_not_fresh",
                "message": "Network projection is missing or stale for the active graph state.",
                "status": projection["status"],
            }
        )
    active_revision_id = projection.get("active_entity_graph_revision_id")
    projection_revision_id = projection.get("projection_active_entity_graph_revision_id")
    if projection["status"] == "fresh" and active_revision_id != projection_revision_id:
        findings.append(
            {
                "severity": "error",
                "code": "network_projection_revision_mismatch",
                "message": (
                    "Fresh network projection metadata does not match the active "
                    "entity graph revision."
                ),
                "active_entity_graph_revision_id": active_revision_id,
                "projection_active_entity_graph_revision_id": projection_revision_id,
                "source_revision_manifest_id": projection.get("source_revision_manifest_id"),
            }
        )
    node_totals = (projection.get("node_coverage") or {}).get("totals") or {}
    missing_eligible = int(node_totals.get("missing_eligible_nodes") or 0)
    projected_excluded = int(node_totals.get("projected_excluded_nodes") or 0)
    if projection["status"] == "fresh" and missing_eligible:
        findings.append(
            {
                "severity": "error",
                "code": "network_projection_missing_eligible_nodes",
                "message": (
                    "Network projection is missing active entities that match the "
                    "current projection eligibility policy."
                ),
                "missing_eligible_nodes": missing_eligible,
                "eligible_entities": int(node_totals.get("eligible_entities") or 0),
                "projected_eligible_nodes": int(node_totals.get("projected_eligible_nodes") or 0),
                "by_type": [
                    row
                    for row in (projection.get("node_coverage") or {}).get("by_type", [])
                    if int(row.get("missing_eligible_nodes") or 0) > 0
                ][:10],
            }
        )
    if projected_excluded:
        findings.append(
            {
                "severity": "error",
                "code": "network_projection_contains_excluded_nodes",
                "message": (
                    "Network projection contains entities excluded by the current "
                    "projection eligibility policy."
                ),
                "projected_excluded_nodes": projected_excluded,
                "by_type": [
                    row
                    for row in (projection.get("node_coverage") or {}).get("by_type", [])
                    if int(row.get("projected_excluded_nodes") or 0) > 0
                ][:10],
            }
        )
    projected_nodes = int(node_totals.get("projected_nodes") or 0)
    stored_node_count = projection.get("node_count")
    if projection["status"] == "fresh" and stored_node_count is not None:
        stored_nodes = int(stored_node_count or 0)
        if stored_nodes != projected_nodes:
            findings.append(
                {
                    "severity": "error",
                    "code": "network_projection_node_count_mismatch",
                    "message": (
                        "Fresh network projection metadata node count does not match "
                        "valid projected node coverage."
                    ),
                    "stored_node_count": stored_nodes,
                    "covered_projected_nodes": projected_nodes,
                }
            )
    node_integrity = projection.get("node_integrity") or {}
    failed_node_checks = {
        key: int(node_integrity.get(key) or 0)
        for key in (
            "missing_endpoint_nodes",
            "archived_endpoint_nodes",
            "cross_scope_endpoint_nodes",
            "policy_excluded_endpoint_nodes",
        )
        if int(node_integrity.get(key) or 0) > 0
    }
    if failed_node_checks:
        findings.append(
            {
                "severity": "error",
                "code": "network_projection_node_integrity_failed",
                "message": (
                    "Network projection contains materialized nodes that are not "
                    "active eligible entities in the current project scope."
                ),
                "checks": failed_node_checks,
            }
        )
    edge_integrity = projection.get("edge_integrity") or {}
    failed_edge_checks = {
        key: int(edge_integrity.get(key) or 0)
        for key in (
            "missing_source_node_edges",
            "missing_target_node_edges",
            "missing_endpoint_edges",
            "archived_endpoint_edges",
            "cross_scope_endpoint_edges",
            "policy_excluded_endpoint_edges",
            "self_loop_edges",
        )
        if int(edge_integrity.get(key) or 0) > 0
    }
    if failed_edge_checks:
        findings.append(
            {
                "severity": "error",
                "code": "network_projection_edge_integrity_failed",
                "message": (
                    "Network projection contains materialized edges whose endpoints "
                    "are not active projected entities under the current graph revision."
                ),
                "checks": failed_edge_checks,
            }
        )


def _add_semantic_findings(
    findings: list[dict[str, Any]],
    semantic: dict[str, Any],
) -> None:
    configured_without_outputs = semantic["configured_semantic_fact_lifts_without_outputs"]
    if configured_without_outputs:
        findings.append(
            {
                "severity": "error",
                "code": "semantic_fact_lift_outputs_missing",
                "message": (
                    "Active source-defined semantic fact-lift mappings have materialized "
                    "fact rows but no semantic relationship contributions."
                ),
                "fact_entity_types": [
                    {
                        "entity_type": row["fact_entity_type"],
                        "semantic_lift_key": row.get("semantic_lift_key"),
                        "latest_materialized_rows": row["latest_materialized_rows"],
                        "configured_lifts": row["configured_lifts"],
                    }
                    for row in configured_without_outputs[:10]
                ],
            }
        )
    unbound_lifts = [
        row
        for row in semantic["semantic_fact_lift_contributions"]
        if int(row.get("unbound_contributions") or 0) > 0
    ]
    if unbound_lifts:
        findings.append(
            {
                "severity": "error",
                "code": "semantic_fact_lift_relationships_unbound",
                "message": (
                    "Semantic fact-lift relationship contributions exist without canonical "
                    "relationship bindings."
                ),
                "relationship_types": [
                    {
                        "relationship_type": row["relationship_type"],
                        "unbound_contributions": row["unbound_contributions"],
                        "contributions": row["contributions"],
                    }
                    for row in unbound_lifts[:10]
                ],
            }
        )
    summary = semantic["semantic_fact_lift_summary"]
    missing_evidence_locators = int(summary.get("missing_evidence_locators") or 0)
    if missing_evidence_locators:
        findings.append(
            {
                "severity": "error",
                "code": "semantic_fact_lift_evidence_missing",
                "message": (
                    "Semantic fact-lift relationship contributions are missing granular "
                    "evidence locators."
                ),
                "missing_evidence_locators": missing_evidence_locators,
                "contributions": int(summary.get("contributions") or 0),
                "evidence_located": int(summary.get("evidence_located") or 0),
            }
        )
    missing_evidence_summaries = int(summary.get("missing_evidence_summaries") or 0)
    if missing_evidence_summaries:
        findings.append(
            {
                "severity": "error",
                "code": "semantic_fact_lift_evidence_summary_missing",
                "message": (
                    "Semantic fact-lift relationship contributions are missing "
                    "human-readable evidence summaries."
                ),
                "missing_evidence_summaries": missing_evidence_summaries,
                "contributions": int(summary.get("contributions") or 0),
                "evidence_summarized": int(summary.get("evidence_summarized") or 0),
            }
        )
    support_quality = semantic["semantic_fact_lift_support_quality"]
    repeated_support = int(support_quality.get("repeated_evidence_support_contributions") or 0)
    if repeated_support:
        findings.append(
            {
                "severity": "error",
                "code": "semantic_fact_lift_repeated_evidence_support",
                "message": (
                    "Semantic fact-lift relationship support reuses the same evidence "
                    "locator for the same canonical edge."
                ),
                "repeated_evidence_support_contributions": repeated_support,
                "samples": support_quality.get("repeated_evidence_samples") or [],
            }
        )
    opportunities = semantic["source_defined_lift_opportunities"]
    if opportunities:
        findings.append(
            {
                "severity": "warning",
                "code": "semantic_fact_lift_opportunities",
                "message": (
                    "Active fact mappings have multiple endpoint roles but no source-defined "
                    "semantic fact lift."
                ),
                "fact_entity_types": [
                    {
                        "entity_type": row["fact_entity_type"],
                        "latest_materialized_rows": row["latest_materialized_rows"],
                    }
                    for row in opportunities[:10]
                ],
            }
        )


__all__ = ["collect_ontology_e2e_path_audit"]
