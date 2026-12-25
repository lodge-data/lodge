"""Materialization findings for ontology path audits."""

from __future__ import annotations

from typing import Any


def add_materialization_findings(
    findings: list[dict[str, Any]],
    materialization: dict[str, Any],
) -> None:
    source_health = materialization.get("source_health") or {}
    source_recovery = materialization.get("source_recovery") or {}
    unreadable = int(source_health.get("unreadable_mappings") or 0)
    degraded = int(source_health.get("degraded_mappings") or 0)
    unknown = int(source_health.get("unknown_mappings") or 0)
    if unreadable:
        findings.append(
            {
                "severity": "error",
                "code": "active_mapping_sources_unreadable",
                "message": (
                    "At least one active tabular ontology mapping has unreadable source data."
                ),
                "mappings": unreadable,
                "details": _source_health_details(source_health, "unreadable"),
                "recovery": _source_recovery_finding_payload(source_recovery),
            }
        )
    if unknown:
        findings.append(
            {
                "severity": "error",
                "code": "active_mapping_sources_unknown",
                "message": (
                    "At least one active tabular ontology mapping source could not be verified."
                ),
                "mappings": unknown,
                "details": _source_health_details(source_health, "unknown"),
            }
        )
    if degraded:
        findings.append(
            {
                "severity": "warning",
                "code": "active_mapping_sources_degraded",
                "message": (
                    "At least one active tabular ontology mapping is using fallback source storage."
                ),
                "mappings": degraded,
                "details": _source_health_details(source_health, "degraded"),
                "recovery": _source_recovery_finding_payload(source_recovery),
            }
        )
    _add_source_freshness_findings(findings, materialization)
    _add_inactive_output_findings(findings, materialization)
    _add_blocked_projection_findings(findings, materialization)
    _add_mapping_status_findings(findings, materialization)


def _add_source_freshness_findings(
    findings: list[dict[str, Any]],
    materialization: dict[str, Any],
) -> None:
    freshness = materialization.get("source_transaction_freshness") or {}
    stale = int(freshness.get("stale_mappings") or 0)
    if stale:
        findings.append(
            {
                "severity": "error",
                "code": "active_mapping_materialization_source_stale",
                "message": (
                    "At least one active tabular ontology mapping was materialized "
                    "from an older DataTable transaction than the current live source."
                ),
                "mappings": stale,
                "details": freshness.get("details") or [],
            }
        )


def _add_inactive_output_findings(
    findings: list[dict[str, Any]],
    materialization: dict[str, Any],
) -> None:
    inactive_outputs = materialization.get("inactive_mapping_outputs") or {}
    inactive_entities = int(inactive_outputs.get("active_entities_from_inactive_mappings") or 0)
    inactive_relationships = int(
        inactive_outputs.get("active_relationships_from_inactive_mappings") or 0
    )
    if inactive_entities:
        findings.append(
            {
                "severity": "error",
                "code": "active_entities_from_inactive_tabular_mappings",
                "message": (
                    "Active canonical entities still rely only on inactive tabular mappings."
                ),
                "count": inactive_entities,
                "details": inactive_outputs.get("entity_samples") or [],
            }
        )
    if inactive_relationships:
        findings.append(
            {
                "severity": "error",
                "code": "active_relationships_from_inactive_tabular_mappings",
                "message": (
                    "Active canonical relationships still rely only on inactive tabular mappings."
                ),
                "count": inactive_relationships,
                "details": inactive_outputs.get("relationship_samples") or [],
            }
        )


def _add_blocked_projection_findings(
    findings: list[dict[str, Any]],
    materialization: dict[str, Any],
) -> None:
    blocked = materialization.get("latest_blocked_projection_scopes") or {}
    blocked_summary = blocked.get("summary") or {}
    blocked_scopes = int(blocked_summary.get("latest_blocked_write_scopes") or 0)
    active_blocked_scopes = int(
        blocked_summary.get("active_source_blocked_write_scopes") or 0
    )
    if active_blocked_scopes:
        findings.append(
            {
                "severity": "warning",
                "code": "latest_projection_scopes_blocked",
                "message": (
                    "Some active ontology projection sources still have a blocked "
                    "latest terminal run. Missing, deleted, or archived source history "
                    "is still reported in materialization.latest_blocked_projection_scopes "
                    "but is not treated as a live projection issue."
                ),
                "blocked_write_scopes": blocked_scopes,
                "blocked_source_assets": int(
                    blocked_summary.get("latest_blocked_source_assets") or 0
                ),
                "active_source_blocked_write_scopes": active_blocked_scopes,
                "active_source_blocked_assets": int(
                    blocked_summary.get("active_source_blocked_assets") or 0
                ),
                "by_failure": blocked.get("by_failure") or [],
                "by_source_lifecycle": blocked.get("by_source_lifecycle") or [],
                "samples": blocked.get("samples") or [],
                "details_truncated": int(blocked.get("details_truncated") or 0),
            }
        )


def _add_mapping_status_findings(
    findings: list[dict[str, Any]],
    materialization: dict[str, Any],
) -> None:
    for row in materialization["latest_mapping_status"]:
        if row["status"] in {"failed", "never_run"}:
            findings.append(
                {
                    "severity": "error",
                    "code": "mapping_materialization_not_completed",
                    "message": "At least one active mapping is not backed by a completed run.",
                    "status": row["status"],
                    "mappings": row["mappings"],
                }
            )
        elif int(row.get("failed_rows") or 0) > 0:
            findings.append(
                {
                    "severity": "warning",
                    "code": "mapping_materialization_failed_rows",
                    "message": "Latest mapping materializations recorded row failures.",
                    "status": row["status"],
                    "failed_rows": row["failed_rows"],
                }
            )


def _source_recovery_finding_payload(source_recovery: dict[str, Any]) -> dict[str, Any]:
    if not source_recovery.get("enabled"):
        return {
            "enabled": False,
            "reason": source_recovery.get("reason"),
        }
    return {
        "enabled": True,
        "active_problem_sources_scanned": int(
            source_recovery.get("active_problem_sources_scanned") or 0
        ),
        "recoverable_mappings": int(source_recovery.get("recoverable_mappings") or 0),
        "unrecoverable_mappings": int(source_recovery.get("unrecoverable_mappings") or 0),
        "recoverable_rows": int(source_recovery.get("recoverable_rows") or 0),
        "recoverable_samples": source_recovery.get("details") or [],
        "recoverable_samples_truncated": int(
            source_recovery.get("details_truncated") or 0
        ),
        "unrecoverable_samples": source_recovery.get("skipped") or [],
        "unrecoverable_samples_truncated": int(
            source_recovery.get("skipped_truncated") or 0
        ),
    }


def _source_health_details(source_health: dict[str, Any], status: str) -> list[dict[str, Any]]:
    return [
        detail
        for detail in source_health.get("details") or []
        if str(detail.get("status") or "") == status
    ]


__all__ = ["add_materialization_findings"]
