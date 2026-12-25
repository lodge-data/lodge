"""Bounded audit summaries for ontology scale harness payloads."""

from __future__ import annotations

from typing import Any


def summarize_identity_accuracy_audit(
    audit: dict[str, Any],
    *,
    limit: int,
) -> dict[str, Any]:
    return {
        "gate_status": audit.get("gate_status"),
        "summary": audit.get("summary"),
        "error_findings": findings_by_severity(
            audit,
            severity="error",
            limit=limit,
        ),
        "warning_findings": findings_by_severity(
            audit,
            severity="warning",
            limit=limit,
        ),
        "info_findings": findings_by_severity(
            audit,
            severity="info",
            limit=limit,
        ),
        "stage_timings_sec": audit.get("stage_timings_sec"),
        "entity_type_stage_timings_sec": {
            str(row.get("entity_type")): row.get("stage_timings_sec")
            for row in audit.get("entity_types", [])
            if row.get("entity_type") and row.get("stage_timings_sec")
        },
    }


def summarize_path_audit(
    audit: dict[str, Any],
    *,
    limit: int,
) -> dict[str, Any]:
    return {
        "gate_status": audit.get("gate_status"),
        "error_findings": findings_by_severity(
            audit,
            severity="error",
            limit=limit,
        ),
        "warning_findings": findings_by_severity(
            audit,
            severity="warning",
            limit=limit,
        ),
        "info_findings": findings_by_severity(
            audit,
            severity="info",
            limit=limit,
        ),
        "relationship_integrity": audit.get("relationships", {}).get("integrity"),
        "relationship_support_distribution": (
            audit.get("relationships", {}).get("support_distribution")
        ),
        "entity_projection_stage_timings_sec": (
            audit.get("entity_projection", {}).get("stage_timings_sec")
        ),
        "relationship_stage_timings_sec": (audit.get("relationships", {}).get("stage_timings_sec")),
        "resolution_stage_timings_sec": (audit.get("resolution", {}).get("stage_timings_sec")),
        "network_projection": audit.get("network_projection"),
        "network_projection_stage_timings_sec": (
            audit.get("network_projection", {}).get("stage_timings_sec")
        ),
        "resolution": audit.get("resolution"),
        "semantic_relationship_projection": audit.get("semantic_relationship_projection"),
        "stage_timings_sec": audit.get("stage_timings_sec"),
    }


def findings_by_severity(
    audit: dict[str, Any],
    *,
    severity: str,
    limit: int,
) -> list[dict[str, Any]]:
    return [
        finding for finding in audit.get("findings", []) if finding.get("severity") == severity
    ][:limit]
