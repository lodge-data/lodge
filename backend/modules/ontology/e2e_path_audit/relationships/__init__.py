"""Relationship collectors for ontology path audits."""

from __future__ import annotations

import time
from typing import Any

from sqlmodel import Session

from backend.core.network.projections.sql.signatures import _transaction_is_read_only
from backend.models.projects.projects import Project
from backend.modules.ontology.e2e_path_audit.relationships.summary import (
    relationship_contributions_by_projector_and_type,
)
from backend.modules.ontology.e2e_path_audit.relationships.support import (
    relationship_contribution_integrity,
    relationship_high_support_samples,
    relationship_support_distribution,
)
from backend.modules.ontology.e2e_path_audit.shared import row_dict
from backend.modules.ontology.read_models.revision import (
    active_entity_graph_revision_id_for_project,
)
from backend.modules.ontology.relationship_integrity import (
    relationship_integrity_row,
    set_relationship_integrity_work_mem,
)


def relationship_payload(
    session: Session,
    project: Project,
    *,
    limit: int,
    sample_size: int,
) -> dict[str, Any]:
    set_relationship_integrity_work_mem(session)
    stage_timings: dict[str, float] = {}
    active_revision_id = active_entity_graph_revision_id_for_project(
        session,
        project_id=project.id,
    )
    read_only = _transaction_is_read_only(session)
    memberships_staged = active_revision_id is not None and not read_only
    integrity = _timed(
        stage_timings,
        "integrity",
        lambda: relationship_integrity_row(
            session,
            project,
            active_revision_id=active_revision_id,
            memberships_staged=memberships_staged,
        ),
    )
    integrity_payload = row_dict(integrity)
    totals = _timed(
        stage_timings,
        "totals",
        lambda: _relationship_totals_from_integrity(integrity_payload),
    )
    contribution_integrity = _timed(
        stage_timings,
        "contribution_integrity",
        lambda: relationship_contribution_integrity(
            session,
            project,
        ),
    )
    relationships_are_known_valid = (
        int(contribution_integrity.get("missing_relationship_contributions") or 0) == 0
    )
    support = _timed(
        stage_timings,
        "support_distribution",
        lambda: relationship_support_distribution(
            session,
            project,
            total_edges=int(totals["relationships"]),
            relationships_are_known_valid=relationships_are_known_valid,
        ),
    )
    _annotate_relationship_locator_totals(totals, support)
    _annotate_revision_recovery(integrity_payload)
    return {
        "totals": totals,
        "integrity": integrity_payload,
        "contribution_integrity": contribution_integrity,
        "support_distribution": support,
        "contributions_by_projector_and_type": _timed(
            stage_timings,
            "contributions_by_projector_and_type",
            lambda: relationship_contributions_by_projector_and_type(
                session,
                project,
                limit=limit,
                relationships_are_known_valid=relationships_are_known_valid,
            ),
        ),
        "high_support_samples": _timed(
            stage_timings,
            "high_support_samples",
            lambda: relationship_high_support_samples(
                session,
                project,
                sample_size=sample_size,
                support_distribution=support,
                use_staged_memberships=memberships_staged,
                active_revision_id=active_revision_id,
            ),
        ),
        "stage_timings_sec": stage_timings,
    }


def _timed(stage_timings: dict[str, float], stage_name: str, operation: Any) -> Any:
    started = time.perf_counter()
    try:
        return operation()
    finally:
        stage_timings[stage_name] = round(time.perf_counter() - started, 3)


def _relationship_totals_from_integrity(integrity: dict[str, Any]) -> dict[str, int]:
    return {
        "relationships": int(integrity.pop("audit_total_relationships") or 0),
        "source_asset_bound": int(
            integrity.pop("audit_source_asset_bound_relationships") or 0
        ),
        "source_located": int(integrity.pop("audit_source_located_relationships") or 0),
        "projected": int(integrity.pop("audit_projected_relationships") or 0),
    }


def _annotate_relationship_locator_totals(
    totals: dict[str, int],
    support_distribution: dict[str, Any],
) -> None:
    totals["canonical_row_source_asset_bound"] = totals["source_asset_bound"]
    totals["canonical_row_source_located"] = totals["source_located"]
    totals["source_asset_bound"] = int(
        support_distribution.get("supported_edges_with_source_asset") or 0
    )
    totals["source_located"] = int(
        support_distribution.get("supported_edges_with_any_locator") or 0
    )
    totals["read_model_source_asset_bound"] = totals["source_asset_bound"]
    totals["read_model_source_located"] = totals["source_located"]
    totals["evidence_located"] = int(
        support_distribution.get("supported_edges_with_evidence_locator") or 0
    )
    totals["provenance_located"] = int(
        support_distribution.get("supported_edges_with_any_locator") or 0
    )


def _annotate_revision_recovery(integrity: dict[str, Any]) -> None:
    raw_archived = int(integrity.get("raw_archived_endpoint_edges") or 0)
    canonical_archived = int(integrity.get("archived_endpoint_edges") or 0)
    recovered = max(raw_archived - canonical_archived, 0)
    integrity["revision_recovered_archived_endpoint_edges"] = recovered
    if raw_archived == 0:
        status = "not_needed"
    elif canonical_archived == 0:
        status = "fully_recovered"
    elif recovered > 0:
        status = "partially_recovered"
    else:
        status = "not_recovered"
    integrity["revision_recovery_status"] = status


def add_relationship_findings(
    findings: list[dict[str, Any]],
    relationships: dict[str, Any],
) -> None:
    integrity = relationships["integrity"]
    for key in (
        "missing_endpoint_edges",
        "cross_scope_endpoint_edges",
        "archived_endpoint_edges",
        "undefined_relationship_type_edges",
        "endpoint_type_mismatch_edges",
        "canonical_self_loop_edges",
    ):
        if int(integrity.get(key) or 0) > 0:
            findings.append(
                {
                    "severity": "error",
                    "code": key,
                    "message": "Canonical relationships failed an integrity check.",
                    "count": int(integrity[key]),
                }
            )
    contribution_integrity = relationships["contribution_integrity"]
    unbound = int(contribution_integrity.get("unbound_contributions") or 0)
    if unbound:
        findings.append(
            {
                "severity": "error",
                "code": "unbound_relationship_contributions",
                "message": "Active relationship contributions are not bound to canonical edges.",
                "count": unbound,
            }
        )
    missing_relationship = int(
        contribution_integrity.get("missing_relationship_contributions") or 0
    )
    if missing_relationship:
        findings.append(
            {
                "severity": "error",
                "code": "missing_relationship_contributions",
                "message": "Active contributions point at missing canonical relationships.",
                "count": missing_relationship,
            }
        )
    read_model_mismatches = int(
        contribution_integrity.get("relationship_read_model_mismatch_contributions")
        or 0
    )
    if read_model_mismatches:
        findings.append(
            {
                "severity": "error",
                "code": "relationship_read_model_mismatch_contributions",
                "message": (
                    "Active relationship contributions disagree with canonical "
                    "relationship read-model endpoints or type."
                ),
                "count": read_model_mismatches,
            }
        )
    compact_integrity_messages = {
        "branch_scope_mismatch_assertions": (
            "Compact relationship assertions disagree with their source-row branch scope."
        ),
        "source_kind_mismatch_assertions": (
            "Compact relationship assertions reference non-entity row contributions."
        ),
        "relationship_scope_mismatch_assertions": (
            "Compact relationship assertions cross project, tenant, or branch scope."
        ),
        "reserved_branch_scope_assertions": (
            "A real project branch uses the reserved Main scope identifier."
        ),
    }
    for code, message in compact_integrity_messages.items():
        count = int(contribution_integrity.get(code) or 0)
        if count:
            findings.append(
                {
                    "severity": "error",
                    "code": code,
                    "message": message,
                    "count": count,
                }
            )
    support = relationships["support_distribution"]
    missing_source_assets = int(support.get("supported_edges_missing_source_asset") or 0)
    if missing_source_assets:
        findings.append(
            {
                "severity": "error",
                "code": "relationship_edges_missing_source_assets",
                "message": (
                    "Supported canonical relationships are missing source asset bindings."
                ),
                "count": missing_source_assets,
            }
        )
    unsupported_edges = int(support.get("unsupported_edges") or 0)
    if unsupported_edges:
        findings.append(
            {
                "severity": "error",
                "code": "unsupported_relationship_edges",
                "message": "Canonical relationships are missing active contribution evidence.",
                "count": unsupported_edges,
            }
        )
    missing_evidence_locators = int(
        support.get("supported_edges_missing_evidence_locator") or 0
    )
    if missing_evidence_locators:
        findings.append(
            {
                "severity": "error",
                "code": "relationship_edges_missing_evidence_locators",
                "message": (
                    "Supported canonical relationships are missing granular "
                    "active contribution evidence locators."
                ),
                "count": missing_evidence_locators,
            }
        )


__all__ = ["add_relationship_findings", "relationship_payload"]
