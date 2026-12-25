"""Storage-health gates for ontology scale harnesses."""

from __future__ import annotations

from typing import Any

from backend.modules.ontology.e2e_scale.storage.tables import STORAGE_FOOTPRINT_TABLES

STORAGE_HEALTH_BYTES_PER_ROW_LIMITS = {
    "asset_edges": 8_192.0,
    "entities": 8_192.0,
    "entity_identifier_claims": 4_096.0,
    "entity_relationships": 12_288.0,
    "entity_resolution_candidates": 16_384.0,
    "entity_tabular_contributions": 8_192.0,
    "ontology_property_provenance": 8_192.0,
    "ontology_relationship_contributions": 8_192.0,
    "tabular_relationship_assertions": 1_024.0,
}
STORAGE_HEALTH_MIN_ROWS_BY_TABLE = {
    "entity_resolution_candidates": 100,
    # Ratio gates are noisy on small projected relationship tables because the
    # fixed cost of required lookup indexes dominates the heap. Keep these gates
    # focused on project-scale runs where the ratio reflects real write/storage
    # pressure instead of a tiny fixture's index floor.
    "entity_relationships": 50_000,
    "network_graph_projection_edges": 50_000,
    "ontology_relationship_contributions": 50_000,
    "tabular_relationship_assertions": 50_000,
}
STORAGE_HEALTH_DEAD_ROW_RATIO_LIMITS = {
    "asset_edges": 0.10,
    "entities": 0.10,
    "entity_identifier_claims": 0.10,
    "entity_relationships": 0.10,
    "entity_tabular_contributions": 0.10,
    "network_graph_projection_edges": 0.10,
    "network_graph_projection_nodes": 0.10,
    "ontology_entity_contributions": 0.10,
    "ontology_property_provenance": 0.10,
    "ontology_relationship_contributions": 0.10,
    "tabular_relationship_assertions": 0.10,
}
STORAGE_HEALTH_INDEX_TO_HEAP_RATIO_LIMITS = {
    "asset_edges": 1.50,
    "entities": 1.50,
    "entity_identifier_claims": 1.50,
    "entity_relationships": 1.50,
    "entity_tabular_contributions": 1.50,
    # Projection edges need three live lookup paths: global LOD windows,
    # source-centered adjacency, and target-centered adjacency/shortest path.
    # A freshly materialized projection sits near 1.50 even without bloat.
    "network_graph_projection_edges": 1.55,
    "network_graph_projection_nodes": 1.50,
    "ontology_entity_contributions": 2.00,
    "ontology_property_provenance": 1.50,
    "ontology_relationship_contributions": 1.50,
    "tabular_relationship_assertions": 1.50,
}
STORAGE_HEALTH_INDEX_BYTES_PER_ROW_LIMITS = {
    "asset_edges": 1_024.0,
    "entities": 2_048.0,
    "entity_identifier_claims": 1_536.0,
    "entity_relationships": 2_048.0,
    "entity_tabular_contributions": 2_048.0,
    "network_graph_projection_edges": 512.0,
    "network_graph_projection_nodes": 512.0,
    "ontology_entity_contributions": 2_048.0,
    "ontology_property_provenance": 2_048.0,
    "ontology_relationship_contributions": 2_048.0,
    "tabular_relationship_assertions": 1_024.0,
}
STORAGE_HEALTH_MIN_ROWS = 1_000


def storage_health_findings(storage: dict[str, Any]) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    tables = dict(storage.get("tables") or {})
    findings.extend(
        _metric_threshold_findings(
            tables=tables,
            thresholds=STORAGE_HEALTH_BYTES_PER_ROW_LIMITS,
            metric="bytes_per_row",
            code="storage_physical_footprint_per_row_high",
            summary_unit="bytes/row",
            recommendation=(
                "Run table rewrite/repack maintenance after large committed prunes; "
                "ordinary VACUUM refreshes statistics but does not return heap files "
                "to a compact physical layout."
            ),
        )
    )
    findings.extend(
        _metric_threshold_findings(
            tables=tables,
            thresholds=STORAGE_HEALTH_DEAD_ROW_RATIO_LIMITS,
            metric="estimated_dead_row_ratio",
            code="storage_estimated_dead_row_ratio_high",
            summary_unit="dead-row ratio",
            recommendation=(
                "Run VACUUM (ANALYZE) on high-churn ontology tables before trusting "
                "scale measurements or planning another large projection/resolution run."
            ),
        )
    )
    findings.extend(
        _index_ratio_findings(
            tables=tables,
            recommendation=(
                "Run REINDEX on high-churn ontology tables after repeated projection "
                "or resolution churn; large indexes slow write-heavy scale runs."
            ),
        )
    )
    candidate_retention = dict(storage.get("candidate_retention") or {})
    stale_non_review_rows = int(candidate_retention.get("stale_non_review_rows") or 0)
    if stale_non_review_rows:
        findings.append(
            {
                "severity": "warning",
                "code": "resolution_stale_non_review_candidates_retained",
                "table": "entity_resolution_candidates",
                "metric": "stale_non_review_rows",
                "value": stale_non_review_rows,
                "threshold": 0,
                "row_count": stale_non_review_rows,
                "inactive_contract_non_review_rows": int(
                    candidate_retention.get("inactive_contract_non_review_rows") or 0
                ),
                "active_policy_unretained_non_review_rows": int(
                    candidate_retention.get(
                        "active_policy_unretained_non_review_rows"
                    )
                    or 0
                ),
                "summary": (
                    "entity_resolution_candidates retains "
                    f"{stale_non_review_rows} stale non-review pair rows that "
                    "aggregate-first resolution policy does not retain"
                ),
                "recommendation": (
                    "Run stale candidate pruning before trusting candidate storage "
                    "growth on large resolution runs."
                ),
            }
        )
    return findings


def storage_health_finding_tables(storage: dict[str, Any]) -> tuple[str, ...]:
    findings = list(storage.get("health_findings") or storage_health_findings(storage))
    tables = {
        str(finding["table"])
        for finding in findings
        if finding.get("code") == "storage_physical_footprint_per_row_high"
        and finding.get("table") in STORAGE_FOOTPRINT_TABLES
    }
    return tuple(table for table in STORAGE_FOOTPRINT_TABLES if table in tables)


def _index_ratio_findings(
    *,
    tables: dict[str, Any],
    recommendation: str,
) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    for table_name, ratio_threshold in sorted(
        STORAGE_HEALTH_INDEX_TO_HEAP_RATIO_LIMITS.items()
    ):
        table = dict(tables.get(table_name) or {})
        row_count = int(table.get("row_count") or 0)
        ratio = table.get("index_to_heap_ratio")
        index_bytes_per_row = table.get("index_bytes_per_row")
        min_rows = STORAGE_HEALTH_MIN_ROWS_BY_TABLE.get(
            table_name,
            STORAGE_HEALTH_MIN_ROWS,
        )
        if row_count < min_rows or ratio is None or index_bytes_per_row is None:
            continue
        ratio_value = float(ratio)
        index_bytes_value = float(index_bytes_per_row)
        index_bytes_threshold = STORAGE_HEALTH_INDEX_BYTES_PER_ROW_LIMITS[table_name]
        if ratio_value <= ratio_threshold or index_bytes_value <= index_bytes_threshold:
            continue
        findings.append(
            {
                "severity": "warning",
                "code": "storage_index_to_heap_ratio_high",
                "table": table_name,
                "metric": "index_to_heap_ratio",
                "value": ratio_value,
                "threshold": ratio_threshold,
                "secondary_metric": "index_bytes_per_row",
                "secondary_value": index_bytes_value,
                "secondary_threshold": index_bytes_threshold,
                "row_count": row_count,
                "mib": table.get("mib"),
                "summary": (
                    f"{table_name} has index_to_heap_ratio {ratio_value:.6f} "
                    f"and index_bytes_per_row {index_bytes_value:.6f}, above "
                    f"the scale-health thresholds {ratio_threshold:.6f} "
                    "index-to-heap ratio and "
                    f"{index_bytes_threshold:.6f} index bytes/row"
                ),
                "recommendation": recommendation,
            }
        )
    return findings


def _metric_threshold_findings(
    *,
    tables: dict[str, Any],
    thresholds: dict[str, float],
    metric: str,
    code: str,
    summary_unit: str,
    recommendation: str,
) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    for table_name, threshold in sorted(thresholds.items()):
        table = dict(tables.get(table_name) or {})
        row_count = int(table.get("row_count") or 0)
        raw_value = table.get(metric)
        min_rows = STORAGE_HEALTH_MIN_ROWS_BY_TABLE.get(
            table_name,
            STORAGE_HEALTH_MIN_ROWS,
        )
        if row_count < min_rows or raw_value is None:
            continue
        value = float(raw_value)
        if value <= threshold:
            continue
        findings.append(
            {
                "severity": "warning",
                "code": code,
                "table": table_name,
                "metric": metric,
                "value": round(value, 6 if "ratio" in metric else 3),
                "threshold": threshold,
                "row_count": row_count,
                "mib": table.get("mib"),
                "summary": (
                    f"{table_name} has {metric} {value:.6f}, above "
                    f"the scale-health threshold {threshold:.6f} {summary_unit}"
                ),
                "recommendation": recommendation,
            }
        )
    return findings
