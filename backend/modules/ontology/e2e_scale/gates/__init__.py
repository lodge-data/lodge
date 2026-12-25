"""Gate evaluation for the committed ontology E2E scale harness."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from backend.modules.ontology.e2e_scale.asset_boundary import (
    asset_boundary_scope_failures,
)
from backend.modules.ontology.e2e_scale.gates.fidelity import (
    resolution_fidelity_failures,
)
from backend.modules.ontology.e2e_scale.gates.identity import identity_accuracy_failures
from backend.modules.ontology.e2e_scale.gates.projection import (
    audit_warning_failures,
    network_projection_quality_failures,
)
from backend.modules.ontology.e2e_scale.gates.relationships import (
    relationship_quality_failures,
)
from backend.modules.ontology.e2e_scale.gates.resolution import (
    resolution_audit_quality_failures,
)
from backend.modules.ontology.e2e_scale.gates.runtime_budget import (
    runtime_budget_failures,
)
from backend.modules.ontology.e2e_scale.gates.semantic_lift_coverage import (
    semantic_fact_lift_output_failures,
)
from backend.modules.ontology.e2e_scale.unstructured import (
    unstructured_scope_failures,
)


@dataclass(frozen=True)
class OntologyE2EScaleGateConfig:
    max_database_mib: float | None = None
    max_table_mib: dict[str, float] = field(default_factory=dict)
    max_table_bytes_per_row: dict[str, float] = field(default_factory=dict)
    max_table_index_to_heap_ratio: dict[str, float] = field(default_factory=dict)
    max_table_estimated_dead_row_ratio: dict[str, float] = field(default_factory=dict)
    max_stage_seconds: dict[str, float] = field(default_factory=dict)
    max_fixture_sql_stage_seconds: dict[str, float] = field(default_factory=dict)
    max_audit_stage_seconds: dict[str, float] = field(default_factory=dict)
    max_resolution_stage_seconds: dict[str, float] = field(default_factory=dict)
    max_projection_stage_seconds: dict[str, float] = field(default_factory=dict)
    max_semantic_materialization_stage_seconds: dict[str, float] = field(
        default_factory=dict
    )
    min_semantic_edge_materialization_ratio: float | None = None
    min_semantic_evidence_coverage_ratio: float | None = None
    enforce_storage_health: bool = True


def gate_failures(
    *,
    audit: dict[str, Any],
    resolution: list[dict[str, Any]],
    baseline_counts: dict[str, int],
    active_counts: dict[str, int],
    expected_counts: dict[str, int],
    projection_validation: dict[str, Any],
    fixture_scope_validation: dict[str, Any] | None = None,
    identity_accuracy_audit: dict[str, Any] | None = None,
    fixture: dict[str, Any] | None = None,
    semantic_scope_validation: dict[str, Any] | None = None,
    unstructured_scope_validation: dict[str, Any] | None = None,
    asset_boundary_scope_validation: dict[str, Any] | None = None,
    resolution_fidelity_validation: dict[str, Any] | None = None,
    stage_timings: dict[str, float] | None = None,
    storage: dict[str, Any] | None = None,
    config: OntologyE2EScaleGateConfig | None = None,
) -> list[str]:
    failures: list[str] = []
    for row in resolution:
        if row["status"] != "completed":
            failures.append(f"{row['entity_type']} resolution status is {row['status']!r}")
        if row["graph_revision_id"] and row["graph_revision_id"] != row["activated_revision_id"]:
            failures.append(f"{row['entity_type']} graph revision was not activated")
        failures.extend(_resolution_activation_gate_failures(row))
        failures.extend(_resolution_candidate_storage_failures(row))
    for entity_type, expected in expected_counts.items():
        if int(baseline_counts.get(entity_type) or 0) > 0:
            continue
        actual = int(active_counts.get(entity_type) or 0)
        if actual != expected:
            failures.append(f"{entity_type} active count {actual} != expected {expected}")
    if projection_validation["node_count"] != projection_validation["expected_node_count"]:
        failures.append("network projection node count does not match active eligible entities")
    if projection_validation["edge_count"] != projection_validation["expected_edge_count"]:
        failures.append("network projection edge count does not match canonical relationships")
    if not projection_validation["fresh"]:
        failures.append("network projection signature is stale")
    if (
        projection_validation["active_entity_graph_revision_id"]
        != projection_validation["expected_active_entity_graph_revision_id"]
    ):
        failures.append("network projection is not tied to the active graph revision")
    if audit.get("gate_status") != "pass":
        failures.append("ontology e2e audit gate failed")
    for finding in audit.get("findings", []):
        if finding.get("severity") == "error":
            failures.append(f"ontology e2e audit error: {finding.get('message')}")
        elif finding.get("severity") == "warning":
            failures.extend(audit_warning_failures(finding))
    failures.extend(network_projection_quality_failures(audit))
    failures.extend(relationship_quality_failures(audit))
    failures.extend(resolution_audit_quality_failures(audit))
    failures.extend(identity_accuracy_failures(identity_accuracy_audit))
    if fixture_scope_validation is not None:
        failures.extend(_fixture_scope_failures(fixture_scope_validation))
    if semantic_scope_validation is not None:
        failures.extend(_semantic_scope_failures(semantic_scope_validation))
    if unstructured_scope_validation is not None:
        failures.extend(unstructured_scope_failures(unstructured_scope_validation))
    if asset_boundary_scope_validation is not None:
        failures.extend(asset_boundary_scope_failures(asset_boundary_scope_validation))
    if resolution_fidelity_validation is not None:
        failures.extend(resolution_fidelity_failures(resolution_fidelity_validation))
    if storage is not None and (config is None or config.enforce_storage_health):
        failures.extend(storage_health_failures(storage=storage))
    if config is not None:
        failures.extend(
            runtime_budget_failures(
                stage_timings=stage_timings or {},
                audit=audit,
                resolution=resolution,
                projection_validation=projection_validation,
                fixture=fixture or {},
                max_stage_seconds=config.max_stage_seconds,
                max_fixture_sql_stage_seconds=config.max_fixture_sql_stage_seconds,
                max_audit_stage_seconds=config.max_audit_stage_seconds,
                max_projection_stage_seconds=config.max_projection_stage_seconds,
                max_resolution_stage_seconds=config.max_resolution_stage_seconds,
                max_semantic_materialization_stage_seconds=(
                    config.max_semantic_materialization_stage_seconds
                ),
            )
        )
        failures.extend(_semantic_quality_failures(audit=audit, config=config))
        if storage is not None:
            failures.extend(storage_budget_failures(storage=storage, config=config))
    return failures


def _resolution_activation_gate_failures(row: dict[str, Any]) -> list[str]:
    counts = dict(row.get("counts") or {})
    graph_changes = int(counts.get("graph_changing_decisions") or 0)
    if graph_changes <= 0:
        return []
    status = str(counts.get("activation_gate_status") or "")
    if status == "pass":
        return []
    entity_type = str(row.get("entity_type") or "unknown")
    return [
        f"{entity_type} graph-changing resolution run has activation gate status "
        f"{status!r}, expected 'pass'"
    ]


def _resolution_candidate_storage_failures(row: dict[str, Any]) -> list[str]:
    entity_type = str(row.get("entity_type") or "unknown")
    counts = dict(row.get("counts") or {})
    summary = dict(row.get("candidate_summary") or {})
    failures: list[str] = []
    for source in ("hard_identifier", "composite_key", "probabilistic"):
        source_summary = dict(summary.get(source) or {})
        if bool(source_summary.get("candidate_pairs_truncated")):
            failures.append(f"{entity_type} {source} candidate pairs were truncated")

    stored = int(counts.get("candidates_stored") or 0)
    review_samples = int(counts.get("review_samples_stored") or 0)
    if stored > review_samples:
        failures.append(
            f"{entity_type} resolution stored {stored} candidate(s), "
            f"exceeding bounded QA samples {review_samples}"
        )

    storage = dict(summary.get("candidate_storage") or {})
    if storage:
        retained = int(storage.get("retained") or 0)
        if retained != stored:
            failures.append(
                f"{entity_type} resolution retained candidate count {retained} "
                f"!= stored count {stored}"
            )
    return failures


def _fixture_scope_failures(validation: dict[str, Any]) -> list[str]:
    if not validation.get("enabled"):
        return []
    failures: list[str] = []
    actual = dict(validation.get("actual") or {})
    expected = dict(validation.get("expected") or {})
    for key, expected_value in sorted(expected.items()):
        actual_value = int(actual.get(key) or 0)
        if actual_value != int(expected_value or 0):
            failures.append(
                "current fixture source projection "
                f"{key} count {actual_value} != expected {int(expected_value or 0)}"
            )
    return failures


def _semantic_scope_failures(validation: dict[str, Any]) -> list[str]:
    failures: list[str] = []
    failures.extend(
        semantic_fact_lift_output_failures(
            validation.get("semantic_fact_lift_output_coverage")
        )
    )
    if not validation.get("enabled"):
        return failures
    expected_facts = int(validation.get("expected_fact_rows") or 0)
    expected_tabular = expected_facts * 2
    expected_semantic = expected_facts
    actual_tabular = int(validation.get("tabular_relationship_join_contributions") or 0)
    actual_semantic = int(validation.get("semantic_fact_lift_contributions") or 0)
    semantic_edges = int(validation.get("semantic_fact_lift_edges") or 0)
    unbound = int(validation.get("semantic_fact_lift_unbound_contributions") or 0)
    duplicate_support = int(
        validation.get("semantic_fact_lift_duplicate_support_contributions") or 0
    )
    supported_semantic = semantic_edges + duplicate_support
    evidence_located = int(validation.get("semantic_fact_lift_evidence_located") or 0)
    endpoint_validated = int(
        validation.get("semantic_fact_lift_endpoint_validated_contributions") or 0
    )
    endpoint_mismatches = int(
        validation.get("semantic_fact_lift_endpoint_mismatch_contributions") or 0
    )
    if actual_tabular != expected_tabular:
        failures.append(
            "current semantic fact-lift tabular relationship contribution count "
            f"{actual_tabular} != expected {expected_tabular}"
        )
    if actual_semantic != expected_semantic:
        failures.append(
            "current semantic fact-lift contribution count "
            f"{actual_semantic} != expected {expected_semantic}"
        )
    if supported_semantic != expected_semantic:
        failures.append(
            "current semantic fact-lift supported edge contribution count "
            f"{supported_semantic} != expected {expected_semantic}"
        )
    if unbound:
        failures.append(
            f"current semantic fact-lift has {unbound} unbound contribution(s)"
        )
    for key, label in (
        (
            "semantic_fact_lift_missing_relationships",
            "contribution pointing at missing edge",
        ),
        (
            "semantic_fact_lift_missing_source_locators",
            "contribution missing source locator",
        ),
        (
            "semantic_fact_lift_missing_evidence_locators",
            "contribution missing evidence locator",
        ),
        (
            "semantic_fact_lift_read_model_endpoint_mismatches",
            "read-model endpoint mismatch",
        ),
        (
            "semantic_fact_lift_read_model_source_mismatches",
            "read-model source mismatch",
        ),
    ):
        count = int(validation.get(key) or 0)
        if count:
            failures.append(f"current semantic fact-lift has {count} {label}(s)")
    if evidence_located != expected_semantic:
        failures.append(
            "current semantic fact-lift evidence coverage "
            f"{evidence_located} != expected {expected_semantic}"
        )
    if endpoint_validated != expected_semantic:
        failures.append(
            "current semantic fact-lift endpoint validation coverage "
            f"{endpoint_validated} != expected {expected_semantic}"
        )
    if endpoint_mismatches:
        failures.append(
            "current semantic fact-lift has "
            f"{endpoint_mismatches} endpoint mismatch contribution(s)"
        )
    return failures


def _semantic_quality_failures(
    *,
    audit: dict[str, Any],
    config: OntologyE2EScaleGateConfig,
) -> list[str]:
    failures: list[str] = []
    summary = dict(
        (audit.get("semantic_relationship_projection") or {}).get(
            "semantic_fact_lift_summary"
        )
        or {}
    )
    if not summary:
        return failures
    failures.extend(
        _ratio_floor_failure(
            label="semantic fact lift edge materialization",
            value=summary.get("edge_materialization_ratio"),
            floor=config.min_semantic_edge_materialization_ratio,
        )
    )
    failures.extend(
        _ratio_floor_failure(
            label="semantic fact lift evidence coverage",
            value=summary.get("evidence_coverage_ratio"),
            floor=config.min_semantic_evidence_coverage_ratio,
        )
    )
    opportunity_rows = int(summary.get("source_defined_lift_opportunity_rows") or 0)
    if opportunity_rows:
        opportunity_types = int(
            summary.get("source_defined_lift_opportunity_fact_types") or 0
        )
        failures.append(
            "source-defined semantic fact lift opportunities remain for "
            f"{opportunity_rows} materialized row(s) across {opportunity_types} fact type(s)"
        )
    return failures


def _ratio_floor_failure(
    *,
    label: str,
    value: Any,
    floor: float | None,
) -> list[str]:
    if floor is None or value is None:
        return []
    ratio = float(value)
    if ratio >= floor:
        return []
    return [f"{label} ratio {ratio:.6f} is below required {floor:.6f}"]


def storage_budget_failures(
    *,
    storage: dict[str, Any],
    config: OntologyE2EScaleGateConfig,
) -> list[str]:
    failures: list[str] = []
    if config.max_database_mib is not None:
        database_mib = float(storage.get("database_mib") or 0)
        if database_mib > config.max_database_mib:
            failures.append(
                f"database footprint {database_mib:.3f} MiB exceeds "
                f"budget {config.max_database_mib:.3f} MiB"
            )
    tables = dict(storage.get("tables") or {})
    for table_name, max_mib in sorted(config.max_table_mib.items()):
        table = dict(tables.get(table_name) or {})
        table_mib = float(table.get("mib") or 0)
        if table_mib > max_mib:
            failures.append(
                f"{table_name} footprint {table_mib:.3f} MiB exceeds budget {max_mib:.3f} MiB"
            )
    for table_name, max_bytes_per_row in sorted(config.max_table_bytes_per_row.items()):
        table = dict(tables.get(table_name) or {})
        bytes_per_row = table.get("bytes_per_row")
        if bytes_per_row is not None and float(bytes_per_row) > max_bytes_per_row:
            failures.append(
                f"{table_name} footprint {float(bytes_per_row):.3f} bytes/row "
                f"exceeds budget {max_bytes_per_row:.3f} bytes/row"
            )
    for table_name, max_ratio in sorted(config.max_table_index_to_heap_ratio.items()):
        table = dict(tables.get(table_name) or {})
        ratio = table.get("index_to_heap_ratio")
        if ratio is not None and float(ratio) > max_ratio:
            failures.append(
                f"{table_name} index-to-heap ratio {float(ratio):.6f} "
                f"exceeds budget {max_ratio:.6f}"
            )
    for table_name, max_ratio in sorted(config.max_table_estimated_dead_row_ratio.items()):
        table = dict(tables.get(table_name) or {})
        ratio = table.get("estimated_dead_row_ratio")
        if ratio is not None and float(ratio) > max_ratio:
            failures.append(
                f"{table_name} estimated dead-row ratio {float(ratio):.6f} "
                f"exceeds budget {max_ratio:.6f}"
            )
    return failures


def storage_health_failures(*, storage: dict[str, Any]) -> list[str]:
    failures: list[str] = []
    for finding in storage.get("health_findings") or []:
        severity = str(finding.get("severity") or "")
        if severity not in {"warning", "error"}:
            continue
        table = str(finding.get("table") or "unknown")
        summary = str(finding.get("summary") or finding.get("code") or "storage health finding")
        failures.append(f"{table} storage health finding: {summary}")
    return failures

__all__ = [
    "OntologyE2EScaleGateConfig",
    "gate_failures",
    "storage_budget_failures",
    "storage_health_failures",
]
