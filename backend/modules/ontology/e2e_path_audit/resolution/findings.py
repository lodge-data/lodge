"""Finding policy for ontology resolution path audits."""

from __future__ import annotations

from typing import Any

from backend.modules.ontology.e2e_path_audit.resolution.claim_reviews import (
    compact_claim_review_actions,
)
from backend.modules.ontology.e2e_path_audit.revision_counts import (
    add_revision_count_findings,
)
from backend.modules.ontology.identity_resolution.candidates.adjudication_constants import (
    resolved_by_hard_constraints,
)
from backend.modules.ontology.identity_resolution.candidates.candidates import (
    review_band_is_anomalous,
)
from backend.modules.ontology.identity_resolution.candidates.scoring_backends import (
    SCALABLE_PROBABILISTIC_SCORING_BACKENDS,
    scalable_probabilistic_scoring_backend,
)


def add_resolution_findings(
    findings: list[dict[str, Any]],
    resolution: dict[str, Any],
) -> None:
    active_revision_rows = resolution.get("active_revision_rows")
    active_revision_row_count = (
        int(active_revision_rows.get("active_rows") or 0) if active_revision_rows is not None else 1
    )
    if active_revision_rows is not None and active_revision_row_count != 1:
        findings.append(
            {
                "severity": "error",
                "code": "entity_graph_revision_active_row_count_invalid",
                "message": "Project must have exactly one active entity graph revision row.",
                "active_rows": active_revision_row_count,
                "active_revision_ids": active_revision_rows.get("active_revision_ids") or [],
                "active_revision_rows_truncated": bool(
                    active_revision_rows.get("active_revision_rows_truncated")
                ),
            }
        )
    add_revision_count_findings(findings, resolution.get("active_revision") or {})
    invalid_contracts = resolution.get("invalid_contracts") or {}
    invalid_count = int(invalid_contracts.get("invalid_contracts") or 0)
    if invalid_count:
        findings.append(
            {
                "severity": "error",
                "code": "invalid_resolution_contracts",
                "message": "Active entity-resolution contracts failed canonical validation.",
                "contracts": invalid_count,
                "details": invalid_contracts.get("details") or [],
            }
        )
    actionable_duplicate_blocks = resolution.get("actionable_duplicate_identifier_blocks") or {}
    actionable_count = int(actionable_duplicate_blocks.get("actionable_blocks") or 0)
    actionable_blocks = list(actionable_duplicate_blocks.get("top") or [])
    if actionable_count:
        findings.append(
            {
                "severity": "error",
                "code": "actionable_duplicate_identifier_blocks",
                "message": (
                    "Duplicate identifier claims remain in contract-governed entity-unique "
                    "or unresolved composite-key paths."
                ),
                "actionable_blocks": actionable_count,
                "actionable_entities": int(
                    actionable_duplicate_blocks.get("actionable_entities") or 0
                ),
                "details": actionable_blocks,
            }
        )
    source_conflicts = resolution.get("source_data_conflicts") or {}
    cannot_link_conflict_blocks = int(source_conflicts.get("cannot_link_conflict_blocks") or 0)
    if cannot_link_conflict_blocks:
        findings.append(
            {
                "severity": "info",
                "code": "protected_source_data_identifier_conflicts",
                "message": (
                    "Trusted source claims disagree, and the affected identifier "
                    "duplicate blocks are protected by cannot-link decisions."
                ),
                "cannot_link_conflict_blocks": cannot_link_conflict_blocks,
                "cannot_link_conflict_entities": int(
                    source_conflicts.get("cannot_link_conflict_entities") or 0
                ),
                "cannot_link_conflict_pairs": int(
                    source_conflicts.get("cannot_link_conflict_pairs") or 0
                ),
                "claim_review_actions": int(source_conflicts.get("claim_review_actions") or 0),
                "samples": _source_conflict_finding_samples(source_conflicts),
            }
        )
    missing_latest_runs = resolution.get("active_entity_types_without_latest_run") or []
    if missing_latest_runs:
        findings.append(
            {
                "severity": "error",
                "code": "resolution_latest_run_missing_for_active_entity_types",
                "message": (
                    "Active non-disabled entity types have no completed or attempted "
                    "contract-backed resolution run."
                ),
                "details": missing_latest_runs,
            }
        )
    for row in resolution["latest_runs_by_type"]:
        _add_latest_run_findings(findings, row)


def _add_latest_run_findings(findings: list[dict[str, Any]], row: dict[str, Any]) -> None:
    counts = dict(row.get("counts") or {})
    metadata = dict(row.get("metadata_json") or {})
    activation_gate = dict(metadata.get("activation_gate") or {})
    candidate_summary = dict(metadata.get("candidate_summary") or {})
    probabilistic_summary = dict(candidate_summary.get("probabilistic") or {})
    review_count = int(counts.get("review") or 0)
    if row.get("status") != "completed":
        findings.append(
            {
                "severity": "error",
                "code": "resolution_latest_run_not_completed",
                "message": "Latest entity-resolution run did not complete.",
                "entity_type": row["entity_type_name"],
                "status": row.get("status"),
            }
        )
    if activation_gate.get("status") == "fail" or bool(activation_gate.get("blocked")):
        findings.append(
            {
                "severity": "error",
                "code": "resolution_activation_gate_failed",
                "message": "Latest entity-resolution run failed its activation gate.",
                "entity_type": row["entity_type_name"],
                "reasons": activation_gate.get("reasons") or [],
            }
        )
    candidate_pairs_considered = int(counts.get("candidate_pairs_considered") or 0)
    if review_band_is_anomalous(review_count, candidate_pairs_considered):
        # Review candidates are never capped (dropping an undecided merge is data
        # loss). A review band this wide relative to all scored pairs is instead a
        # calibration signal: recalibrate thresholds or retrain, do not truncate.
        findings.append(
            {
                "severity": "warning",
                "code": "resolution_review_band_anomalous",
                "message": (
                    "Latest resolution run's review band is a large share of scored "
                    "pairs, signalling a miscalibrated scorer. All review candidates "
                    "were persisted; recalibrate or retrain rather than cap."
                ),
                "entity_type": row["entity_type_name"],
                "review": review_count,
                "candidate_pairs_considered": candidate_pairs_considered,
            }
        )
    _add_candidate_storage_findings(
        findings,
        row=row,
        counts=counts,
        candidate_summary=candidate_summary,
    )
    truncated_sources = _truncated_candidate_sources(candidate_summary)
    if truncated_sources:
        findings.append(
            {
                "severity": "error",
                "code": "resolution_candidate_pairs_truncated",
                "message": "Latest resolution run truncated candidate pairs.",
                "entity_type": row["entity_type_name"],
                "sources": truncated_sources,
                "candidate_pairs": int(counts.get("candidate_pairs_considered") or 0),
            }
        )
    if row.get("contract_strategy") == "probabilistic_auto":
        _add_probabilistic_findings(
            findings,
            row=row,
            counts=counts,
            metadata=metadata,
            activation_gate=activation_gate,
            probabilistic_summary=probabilistic_summary,
        )


def _add_candidate_storage_findings(
    findings: list[dict[str, Any]],
    *,
    row: dict[str, Any],
    counts: dict[str, Any],
    candidate_summary: dict[str, Any],
) -> None:
    entity_type = row["entity_type_name"]
    policy = dict(row.get("candidate_storage_policy") or {})
    if policy and policy.get("mode") != "aggregate_first":
        findings.append(
            {
                "severity": "error",
                "code": "resolution_candidate_storage_policy_not_aggregate_first",
                "message": ("Latest resolution run used a non-aggregate candidate storage policy."),
                "entity_type": entity_type,
                "mode": policy.get("mode"),
            }
        )

    stored = int(counts.get("candidates_stored") or 0)
    review_samples = int(counts.get("review_samples_stored") or 0)
    if stored > review_samples:
        # Under aggregate-first storage only review-band candidates persist, so
        # candidates_stored should equal review_samples_stored. A surplus means
        # non-review (auto-merge / cannot-link) candidates leaked into storage --
        # a storage-policy violation, unrelated to any (now-removed) review cap.
        findings.append(
            {
                "severity": "error",
                "code": "resolution_candidate_storage_exceeds_review_band",
                "message": (
                    "Latest resolution run persisted candidates beyond the review "
                    "band (non-review candidates leaked into storage)."
                ),
                "entity_type": entity_type,
                "candidates_stored": stored,
                "review_samples_stored": review_samples,
            }
        )
    # Note: review_samples_stored is intentionally NOT bounded by qa_sample_size
    # any more. Review-band candidates are undecided merge decisions that must
    # all reach adjudication, so a high review count is not an error -- a large
    # review *fraction* is flagged separately as a calibration anomaly.

    storage = dict(candidate_summary.get("candidate_storage") or {})
    if not storage:
        if stored:
            findings.append(
                {
                    "severity": "error",
                    "code": "resolution_candidate_storage_summary_missing",
                    "message": (
                        "Latest resolution run stored candidates without storage "
                        "retention accounting."
                    ),
                    "entity_type": entity_type,
                    "candidates_stored": stored,
                }
            )
        return

    retained = int(storage.get("retained") or 0)
    if retained != stored:
        findings.append(
            {
                "severity": "error",
                "code": "resolution_candidate_storage_count_mismatch",
                "message": (
                    "Latest resolution run retained candidate count does not match "
                    "stored candidate count."
                ),
                "entity_type": entity_type,
                "retained_candidates": retained,
                "candidates_stored": stored,
            }
        )


def _add_probabilistic_findings(
    findings: list[dict[str, Any]],
    *,
    row: dict[str, Any],
    counts: dict[str, Any],
    metadata: dict[str, Any],
    activation_gate: dict[str, Any],
    probabilistic_summary: dict[str, Any],
) -> None:
    if _probabilistic_run_has_resolution_activity(counts) and (
        activation_gate.get("status") == "not_configured"
        or (
            not activation_gate.get("status")
            and not activation_gate.get("config")
            and not row.get("activation_gate_config")
        )
    ):
        findings.append(
            {
                "severity": "error",
                "code": "resolution_probabilistic_activation_gate_missing",
                "message": (
                    "Latest probabilistic entity-resolution run considered candidates "
                    "or wrote decisions without a configured activation gate."
                ),
                "entity_type": row["entity_type_name"],
                "activity_counts": _probabilistic_activity_counts(counts),
            }
        )
    scoring_backend = str(
        metadata.get("scoring_backend")
        or probabilistic_summary.get("scoring_backend")
        or row.get("engine")
        or ""
    )
    if not scalable_probabilistic_scoring_backend(
        scoring_backend
    ) and not resolved_by_hard_constraints(probabilistic_summary):
        findings.append(
            {
                "severity": "warning",
                "code": "resolution_probabilistic_scoring_fallback",
                "message": (
                    "Latest probabilistic entity-resolution run used a fallback scoring "
                    "backend instead of a scalable probabilistic backend."
                ),
                "entity_type": row["entity_type_name"],
                "scoring_backend": scoring_backend or None,
                "accepted_backends": sorted(SCALABLE_PROBABILISTIC_SCORING_BACKENDS),
            }
        )


def _source_conflict_finding_samples(
    source_conflicts: dict[str, Any],
) -> list[dict[str, Any]]:
    samples: list[dict[str, Any]] = []
    for block in source_conflicts.get("top") or []:
        conflict_samples = block.get("cannot_link_conflict_samples") or []
        samples.append(
            {
                "entity_type": block.get("entity_type"),
                "namespace": block.get("namespace"),
                "normalized_value": block.get("normalized_value")
                or _first_conflict_sample_value(conflict_samples),
                "duplicate_blocks": int(block.get("duplicate_blocks") or 0),
                "duplicate_entities": int(block.get("duplicate_entities") or 0),
                "cannot_link_pairs": int(block.get("cannot_link_pairs") or 0),
                "protected_cannot_link_decisions": int(
                    block.get("protected_cannot_link_decisions") or 0
                ),
                "conflict_sample_count": len(conflict_samples),
                "claim_review_actions": compact_claim_review_actions(
                    conflict_samples,
                    compact_claim_samples=_compact_claim_samples,
                ),
                "protected_decision_samples": _compact_protected_decisions(conflict_samples),
                "conflicting_identifier_namespaces": (
                    _compact_conflicting_identifier_namespaces(conflict_samples)
                ),
            }
        )
    return samples


def _first_conflict_sample_value(conflict_samples: Any) -> Any:
    if not isinstance(conflict_samples, list) or not conflict_samples:
        return None
    first = conflict_samples[0]
    if not isinstance(first, dict):
        return None
    return first.get("normalized_value")


def _compact_protected_decisions(conflict_samples: Any) -> list[dict[str, Any]]:
    if not isinstance(conflict_samples, list) or not conflict_samples:
        return []
    first = conflict_samples[0]
    if not isinstance(first, dict):
        return []
    decisions: list[dict[str, Any]] = []
    for decision in (first.get("protected_decisions") or [])[:5]:
        if not isinstance(decision, dict):
            continue
        decisions.append(
            {
                "decision_id": decision.get("decision_id"),
                "source_entity_id": decision.get("source_entity_id"),
                "candidate_entity_id": decision.get("candidate_entity_id"),
                "source_kind": decision.get("source_kind"),
                "evidence_label": decision.get("evidence_label"),
                "evidence_value": decision.get("evidence_value"),
            }
        )
    return decisions


def _compact_conflicting_identifier_namespaces(conflict_samples: Any) -> list[dict[str, Any]]:
    if not isinstance(conflict_samples, list) or not conflict_samples:
        return []
    first = conflict_samples[0]
    if not isinstance(first, dict):
        return []
    compact: list[dict[str, Any]] = []
    for namespace in first.get("conflicting_identifier_namespaces") or []:
        if not isinstance(namespace, dict):
            continue
        values: list[dict[str, Any]] = []
        for value in namespace.get("values") or []:
            if not isinstance(value, dict):
                continue
            values.append(
                {
                    "normalized_value": value.get("normalized_value"),
                    "entity_count": int(value.get("entity_count") or 0),
                    "claim_count": int(value.get("claim_count") or 0),
                    "source_asset_kinds": list(value.get("source_asset_kinds") or []),
                    "claim_samples": _compact_claim_samples(value.get("claim_samples")),
                }
            )
        compact.append(
            {
                "namespace": namespace.get("namespace"),
                "value_count": len(values),
                "values": values,
            }
        )
    return compact


def _compact_claim_samples(claim_samples: Any) -> list[dict[str, Any]]:
    if not isinstance(claim_samples, list) or not claim_samples:
        return []
    compact: list[dict[str, Any]] = []
    for claim in claim_samples[:3]:
        if not isinstance(claim, dict):
            continue
        compact.append(
            {
                "claim_id": claim.get("claim_id"),
                "entity_id": claim.get("entity_id"),
                "canonical_name": claim.get("canonical_name"),
                "source_asset_kind": claim.get("source_asset_kind"),
                "source_asset_id": claim.get("source_asset_id"),
                "source_locator": claim.get("source_locator"),
                "validation_status": claim.get("validation_status"),
            }
        )
    return compact


def _probabilistic_run_has_resolution_activity(counts: dict[str, Any]) -> bool:
    return any(value > 0 for value in _probabilistic_activity_counts(counts).values())


def _probabilistic_activity_counts(counts: dict[str, Any]) -> dict[str, int]:
    keys = (
        "candidate_pairs_considered",
        "candidates_generated",
        "decisions_written",
        "auto_merge",
        "review",
        "cannot_link",
        "review_total",
        "graph_changing_decisions",
    )
    return {key: int(counts.get(key) or 0) for key in keys}


def _truncated_candidate_sources(candidate_summary: dict[str, Any]) -> list[dict[str, Any]]:
    sources: list[dict[str, Any]] = []
    for source in ("hard_identifier", "composite_key", "probabilistic"):
        summary = dict(candidate_summary.get(source) or {})
        if not bool(summary.get("candidate_pairs_truncated")):
            continue
        detail: dict[str, Any] = {
            "source": source,
            "candidate_pairs": int(summary.get("candidate_pairs") or 0),
        }
        max_candidate_pairs = summary.get("max_candidate_pairs")
        if max_candidate_pairs is not None:
            detail["max_candidate_pairs"] = int(max_candidate_pairs or 0)
        sources.append(detail)
    return sources


__all__ = ["add_resolution_findings"]
