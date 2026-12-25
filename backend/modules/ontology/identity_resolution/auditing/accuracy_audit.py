"""Accuracy and coverage audit for contract-backed entity resolution."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from time import perf_counter
from typing import Any

from sqlmodel import Session

import backend.modules.ontology.identity_resolution.auditing.missing_claim_samples as claim_samples
from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.models.projects.projects import Project
from backend.modules.ontology.document_authority import (
    backfill_document_authority_identifier_claims_for_project,
    document_authority_enrichment_needs_for_project,
)
from backend.modules.ontology.document_context_identifiers.claims import (
    backfill_document_context_identifier_claims_for_project,
)
from backend.modules.ontology.document_context_identifiers.diagnostics import (
    document_context_identifier_claim_diagnostics_for_project,
)
from backend.modules.ontology.identity_resolution.auditing.accuracy_gate import (
    identity_accuracy_findings,
)
from backend.modules.ontology.identity_resolution.auditing.accuracy_metrics import (
    active_contract,
    active_entity_type_names,
    active_entity_types,
    contract_activation_audit_metrics,
    source_mapping_payloads,
)
from backend.modules.ontology.identity_resolution.auditing.accuracy_reasons import why_not_merged
from backend.modules.ontology.identity_resolution.auditing.accuracy_runs import latest_run_payload
from backend.modules.ontology.identity_resolution.auditing.accuracy_summary import (
    identity_accuracy_summary,
)
from backend.modules.ontology.identity_resolution.auditing.document_authority_summary import (
    document_authority_source_context_gaps,
)
from backend.modules.ontology.identity_resolution.auditing.missing_claim_metrics import (
    missing_entity_unique_claim_breakdown,
)
from backend.modules.ontology.identity_resolution.auditing.projection_type_metrics import (
    source_projection_type_mismatches,
)
from backend.modules.ontology.identity_resolution.auditing.relationship_identity_metrics import (
    relationship_identifier_coverage,
)
from backend.modules.ontology.identity_resolution.auditing.scoped_unresolved_targets import (
    scoped_unresolved_target_payloads,
)
from backend.modules.ontology.identity_resolution.claims.claim_quality import (
    identifier_claim_quality_by_namespace,
)
from backend.modules.ontology.identity_resolution.decisions.decision_quality import (
    decision_quality_by_entity_type,
)
from backend.modules.ontology.identity_resolution.profiles import (
    resolution_profile_from_metadata,
    resolution_profile_manifest,
)
from backend.modules.ontology.identity_resolution.source_contracts.source_contract_store import (
    ensure_source_defined_resolution_contracts_for_project,
)
from backend.modules.ontology.identity_resolution.types import _normalize_key
from backend.modules.ontology.tabular_mapping.identifiers.claims import (
    backfill_source_defined_identifier_claims_for_project,
)
from backend.modules.ontology.tabular_mapping.sources.identity_repair import (
    repair_source_identity_definitions_for_project,
)

IDENTITY_AUDIT_RUNTIME_STAGE_SAMPLE_LIMIT = 5


def collect_identity_resolution_accuracy_audit(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type_names: list[str] | None = None,
    repair_source_identity_definitions: bool = False,
    sync_source_defined_contracts: bool = False,
    backfill_source_claims: bool = False,
    document_claim_gap_severity: str = "info",
    sample_size: int = 5,
) -> dict[str, Any]:
    """Return source-evidence coverage and resolution-readiness for a project."""

    project = session.get(Project, project_id)
    if project is None:
        return {"project": None, "error": "project not found"}
    effective_tenant_id = tenant_id if tenant_id is not None else project.tenant_id
    selected = {_normalize_key(item) for item in entity_type_names or [] if item.strip()}
    source_identity_repair = (
        repair_source_identity_definitions_for_project(
            session,
            tenant_id=effective_tenant_id,
            project_id=project.id,
            entity_type_names=entity_type_names,
        )
        if repair_source_identity_definitions
        else {}
    )
    synced_contracts = _sync_source_defined_contracts(
        session,
        tenant_id=effective_tenant_id,
        project=project,
        selected=selected,
        enabled=sync_source_defined_contracts,
    )
    inserted_claims = _backfill_claims(
        session,
        tenant_id=effective_tenant_id,
        project=project,
        selected=selected,
        enabled=backfill_source_claims,
    )

    stage_timings: dict[str, float] = {}
    stage_started = perf_counter()
    rows: list[dict[str, Any]] = []
    entity_rows = active_entity_types(session, project)
    _record_timing(stage_timings, "active_entity_types", stage_started)
    for entity_row in entity_rows:
        entity_type = str(entity_row["entity_type"])
        if selected and entity_type not in selected:
            continue
        stage_started = perf_counter()
        contract = active_contract(
            session,
            tenant_id=effective_tenant_id,
            project_id=project.id,
            entity_type_name=entity_type,
        )
        _record_timing(stage_timings, f"{entity_type}.active_contract", stage_started)
        stage_started = perf_counter()
        rows.append(
            _entity_type_audit(
                session,
                project=project,
                tenant_id=effective_tenant_id,
                entity_type=entity_type,
                entity_count=int(entity_row["count"]),
                contract=contract,
                sample_size=sample_size,
            )
        )
        _record_timing(stage_timings, f"{entity_type}.entity_type_audit", stage_started)

    stage_started = perf_counter()
    summary = identity_accuracy_summary(rows)
    findings = identity_accuracy_findings(
        rows,
        document_claim_gap_severity=document_claim_gap_severity,
    )
    _record_timing(stage_timings, "summary_and_findings", stage_started)
    summary["runtime"] = identity_accuracy_runtime_summary(stage_timings)
    return {
        "project": {
            "id": str(project.id),
            "tenant_id": str(project.tenant_id) if project.tenant_id else None,
            "name": getattr(project, "name", None),
        },
        "options": {
            "repair_source_identity_definitions": repair_source_identity_definitions,
            "source_identity_definitions_repaired": int(
                source_identity_repair.get("mappings_repaired") or 0
            ),
            "source_identity_definition_repair": source_identity_repair,
            "sync_source_defined_contracts": sync_source_defined_contracts,
            "source_defined_contracts_synced": len(synced_contracts),
            "backfill_source_claims": backfill_source_claims,
            "document_claim_gap_severity": document_claim_gap_severity,
            "source_defined_claims_inserted": inserted_claims,
            "sample_size": max(0, sample_size),
            "requested_tenant_id": str(tenant_id) if tenant_id else None,
            "effective_tenant_id": (str(effective_tenant_id) if effective_tenant_id else None),
        },
        "gate_status": "fail" if any(item["severity"] == "error" for item in findings) else "pass",
        "findings": findings,
        "summary": summary,
        "stage_timings_sec": stage_timings,
        "entity_types": rows,
    }


def _backfill_claims(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project: Project,
    selected: set[str],
    enabled: bool,
) -> int:
    if not enabled:
        return 0
    inserted = 0
    for entity_type in selected or set(active_entity_type_names(session, project)):
        inserted += backfill_source_defined_identifier_claims_for_project(
            session,
            tenant_id=tenant_id,
            project_id=project.id,
            entity_type_name=entity_type,
        )
        inserted += backfill_document_context_identifier_claims_for_project(
            session,
            tenant_id=tenant_id,
            project_id=project.id,
            entity_type_name=entity_type,
        )
        authority_result = backfill_document_authority_identifier_claims_for_project(
            session,
            tenant_id=tenant_id,
            project_id=project.id,
            entity_type_name=entity_type,
        )
        inserted += int(authority_result.get("affected_claims") or 0)
    return inserted


def _sync_source_defined_contracts(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project: Project,
    selected: set[str],
    enabled: bool,
) -> list[EntityResolutionContract]:
    if not enabled:
        return []
    contracts: list[EntityResolutionContract] = []
    if not selected:
        return ensure_source_defined_resolution_contracts_for_project(
            session,
            tenant_id=tenant_id,
            project_id=project.id,
        )
    for entity_type in selected:
        contracts.extend(
            ensure_source_defined_resolution_contracts_for_project(
                session,
                tenant_id=tenant_id,
                project_id=project.id,
                entity_type_name=entity_type,
            )
        )
    return contracts


def _entity_type_audit(
    session: Session,
    *,
    project: Project,
    tenant_id: uuid.UUID | None,
    entity_type: str,
    entity_count: int,
    contract: EntityResolutionContract | None,
    sample_size: int,
) -> dict[str, Any]:
    stage_timings: dict[str, float] = {}
    stage_started = perf_counter()
    latest_run = latest_run_payload(
        session,
        project=project,
        entity_type=entity_type,
        sample_size=sample_size,
    )
    _record_timing(stage_timings, "latest_run", stage_started)
    activation_metrics: dict[str, Any] = {}
    if contract is not None:
        stage_started = perf_counter()
        activation_metrics = contract_activation_audit_metrics(
            session,
            tenant_id=tenant_id,
            project_id=project.id,
            contract=contract,
            entity_type_name=entity_type,
        )
        _record_timing(stage_timings, "activation_metrics", stage_started)
    unique_namespaces = list(activation_metrics.get("entity_unique_claim_namespaces") or [])
    claim_quality = _timed(
        stage_timings,
        "identifier_claim_quality",
        lambda: identifier_claim_quality_by_namespace(
            session,
            project,
            entity_type=entity_type,
        ),
    )
    source_mappings = _timed(
        stage_timings,
        "source_mappings",
        lambda: source_mapping_payloads(
            session,
            tenant_id=tenant_id,
            project_id=project.id,
            entity_type=entity_type,
            max_mappings=max(0, sample_size),
        ),
    )
    projection_type_mismatches = _timed(
        stage_timings,
        "source_projection_type_mismatches",
        lambda: source_projection_type_mismatches(
            session,
            project,
            entity_type=entity_type,
            sample_size=sample_size,
        ),
    )
    relationship_coverage = _timed(
        stage_timings,
        "relationship_identifier_coverage",
        lambda: relationship_identifier_coverage(
            session,
            tenant_id=tenant_id,
            project=project,
            target_entity_type=entity_type,
            sample_size=sample_size,
        ),
    )
    claim_breakdown = _timed(
        stage_timings,
        "missing_entity_unique_claim_breakdown",
        lambda: missing_entity_unique_claim_breakdown(
            session,
            project,
            entity_type=entity_type,
            namespaces=unique_namespaces,
            include_source_composite_keys=bool(activation_metrics.get("composite_keys")),
        ),
    )
    decision_quality = _timed(
        stage_timings,
        "decision_quality",
        lambda: decision_quality_by_entity_type(
            session,
            project,
            entity_type=entity_type,
            sample_size=sample_size,
        ),
    )
    stage_started = perf_counter()
    row: dict[str, Any] = {
        "entity_type": entity_type,
        "active_entities": entity_count,
        "contract": _contract_payload(contract),
        "source_mappings": source_mappings,
        "source_projection_type_mismatches": projection_type_mismatches,
        "relationship_identifier_coverage": relationship_coverage,
        "identifier_claim_coverage": claim_quality["coverage"],
        "duplicate_identifier_blocks": claim_quality["duplicate_identifier_blocks"],
        "missing_entity_unique_claim_breakdown": claim_breakdown,
        "conflicting_claim_entities": claim_quality["conflicting_claim_entities"],
        "decision_quality": decision_quality,
        "composite_key_coverage": dict(activation_metrics.get("composite_keys") or {}),
        "latest_run": latest_run,
    }
    _record_timing(stage_timings, "base_payload_assembly", stage_started)
    row["why_not_merged"] = why_not_merged(row, activation_metrics)
    sample_fn = claim_samples.missing_entity_unique_claim_samples_for_reasons
    row["missing_entity_unique_claim_samples"] = _timed(
        stage_timings,
        "missing_entity_unique_claim_samples",
        lambda: sample_fn(
            session,
            project,
            entity_type=entity_type,
            namespaces=unique_namespaces,
            sample_size=sample_size,
            reasons=row["why_not_merged"],
        ),
    )
    breakdown = row.get("missing_entity_unique_claim_breakdown") or {}
    if int(breakdown.get("document_entities") or 0) > 0:
        row["document_context_identifier_claims"] = _timed(
            stage_timings,
            "document_context_identifier_claims",
            lambda: document_context_identifier_claim_diagnostics_for_project(
                session,
                tenant_id=tenant_id,
                project_id=project.id,
                entity_type_name=entity_type,
            ),
        )
        row["document_authority_enrichment"] = _timed(
            stage_timings,
            "document_authority_enrichment",
            lambda: document_authority_enrichment_needs_for_project(
                session,
                tenant_id=tenant_id,
                project_id=project.id,
                entity_type_name=entity_type,
                namespaces=unique_namespaces,
                max_groups=max(0, sample_size),
                max_contexts_per_group=max(0, sample_size),
            ),
        )
        enrichment = row["document_authority_enrichment"]
        enrichment["source_context_gaps"] = document_authority_source_context_gaps(
            row,
            total_missing=int(enrichment.get("total_missing_document_entities") or 0),
        )
    if int(breakdown.get("scoped_unresolved_target_entities") or 0) > 0:
        row["scoped_unresolved_targets"] = _timed(
            stage_timings,
            "scoped_unresolved_targets",
            lambda: scoped_unresolved_target_payloads(
                session,
                project,
                target_entity_type=entity_type,
                namespaces=unique_namespaces,
                max_mappings=max(0, sample_size),
                max_samples_per_mapping=max(0, sample_size),
            ),
        )
    row["stage_timings_sec"] = stage_timings
    row["runtime"] = identity_accuracy_runtime_summary(stage_timings)
    return row


def _timed(
    stage_timings: dict[str, float],
    stage_name: str,
    operation: Callable[[], Any],
) -> Any:
    started_at = perf_counter()
    try:
        return operation()
    finally:
        _record_timing(stage_timings, stage_name, started_at)


def _record_timing(
    stage_timings: dict[str, float],
    stage_name: str,
    started_at: float,
) -> None:
    stage_timings[stage_name] = round(perf_counter() - started_at, 6)


def identity_accuracy_runtime_summary(stage_timings: dict[str, float]) -> dict[str, Any]:
    total_seconds = sum(float(value) for value in stage_timings.values())
    ranked_stages = sorted(
        stage_timings.items(),
        key=lambda item: (-float(item[1]), item[0]),
    )
    slowest_stage = ranked_stages[0] if ranked_stages else None
    return {
        "stage_count": len(stage_timings),
        "total_stage_seconds": round(total_seconds, 3),
        "slowest_stage": slowest_stage[0] if slowest_stage else None,
        "slowest_stage_seconds": (round(float(slowest_stage[1]), 3) if slowest_stage else 0.0),
        "slowest_stages": [
            {
                "stage": stage,
                "seconds": round(float(seconds), 3),
                "share": round(float(seconds) / total_seconds, 6) if total_seconds > 0 else 0.0,
            }
            for stage, seconds in ranked_stages[:IDENTITY_AUDIT_RUNTIME_STAGE_SAMPLE_LIMIT]
        ],
    }


def _contract_payload(contract: EntityResolutionContract | None) -> dict[str, Any] | None:
    if contract is None:
        return None
    profile = resolution_profile_from_metadata(contract.metadata_json, strategy=contract.strategy)
    return {
        "id": str(contract.id),
        "version": contract.version,
        "strategy": contract.strategy,
        "resolution_profile": profile,
        "resolution_profile_manifest": resolution_profile_manifest(profile),
        "source_defined": bool((contract.metadata_json or {}).get("source_defined")),
        "hard_identifier_namespaces": list(contract.hard_identifier_namespaces or []),
        "weak_identifier_namespaces": list(contract.weak_identifier_namespaces or []),
        "qa_sample_size": int(contract.qa_sample_size or 0),
        "identifier_role_config": dict(contract.identifier_role_config or {}),
        "composite_key_config": dict(contract.composite_key_config or {}),
        "activation_gate_config": dict(contract.activation_gate_config or {}),
    }
