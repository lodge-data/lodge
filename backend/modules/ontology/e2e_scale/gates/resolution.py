"""Resolution audit checks for ontology E2E scale gates."""

from __future__ import annotations

from typing import Any

from backend.modules.ontology.identity_resolution.candidates.adjudication_constants import (
    resolved_by_hard_constraints,
)
from backend.modules.ontology.identity_resolution.candidates.candidates import (
    REVIEW_BAND_GATE_FAIL_FRACTION,
    review_band_is_anomalous,
)
from backend.modules.ontology.identity_resolution.candidates.scoring_backends import (
    SCALABLE_PROBABILISTIC_SCORING_BACKENDS,
    scalable_probabilistic_scoring_backend,
)


def resolution_audit_quality_failures(audit: dict[str, Any]) -> list[str]:
    resolution = dict(audit.get("resolution") or {})
    if not resolution:
        return []

    failures: list[str] = []
    invalid_contracts = dict(resolution.get("invalid_contracts") or {})
    invalid_count = int(invalid_contracts.get("invalid_contracts") or 0)
    if invalid_count:
        failures.append(f"resolution audit has {invalid_count} invalid active contract(s)")
    for row in list(resolution.get("active_entity_types_without_latest_run") or []):
        entity_type = str(row.get("entity_type_name") or "unknown")
        active_entities = int(row.get("active_entities") or 0)
        failures.append(
            f"{entity_type} has {active_entities} active entities but no latest "
            "contract-backed resolution run"
        )

    for row in list(resolution.get("latest_runs_by_type") or []):
        failures.extend(_latest_run_failures(dict(row)))
    return failures


def _latest_run_failures(row: dict[str, Any]) -> list[str]:
    entity_type = str(row.get("entity_type_name") or "unknown")
    counts = dict(row.get("counts") or {})
    metadata = dict(row.get("metadata_json") or {})
    activation_gate = dict(metadata.get("activation_gate") or {})
    candidate_summary = dict(metadata.get("candidate_summary") or {})
    failures: list[str] = []

    status = row.get("status")
    if status != "completed":
        failures.append(f"{entity_type} latest resolution audit run status is {status!r}")

    if activation_gate.get("status") == "fail" or bool(activation_gate.get("blocked")):
        failures.append(f"{entity_type} latest resolution audit activation gate failed")

    # Review-band candidates are never capped (dropping an undecided merge is
    # data loss), so a large review queue is not a failure. A large review
    # *fraction* of all scored pairs is, though: it means the scorer is barely
    # discriminating, so its auto-merges cannot be trusted. The gate uses a
    # higher threshold than the advisory warning -- it blocks the run only when
    # the band is wide enough to distrust, not merely worth a look.
    review_count = int(counts.get("review") or 0)
    candidate_pairs_considered = int(counts.get("candidate_pairs_considered") or 0)
    if review_band_is_anomalous(
        review_count, candidate_pairs_considered, REVIEW_BAND_GATE_FAIL_FRACTION
    ):
        failures.append(
            f"{entity_type} latest resolution audit review band is "
            f"{review_count}/{candidate_pairs_considered} of scored pairs, above the "
            f"{REVIEW_BAND_GATE_FAIL_FRACTION:.0%} review-band gate-fail line"
        )

    for source in ("hard_identifier", "composite_key", "probabilistic"):
        source_summary = dict(candidate_summary.get(source) or {})
        if bool(source_summary.get("candidate_pairs_truncated")):
            failures.append(
                f"{entity_type} latest resolution audit {source} candidate pairs were truncated"
            )
    if row.get("contract_strategy") == "probabilistic_auto":
        if _probabilistic_run_has_resolution_activity(counts) and (
            activation_gate.get("status") == "not_configured"
            or (
                not activation_gate.get("status")
                and not activation_gate.get("config")
                and not row.get("activation_gate_config")
            )
        ):
            failures.append(
                f"{entity_type} latest probabilistic resolution audit has "
                "candidate or decision activity without a configured activation gate"
            )
        probabilistic_summary = dict(candidate_summary.get("probabilistic") or {})
        scoring_backend = str(
            metadata.get("scoring_backend")
            or probabilistic_summary.get("scoring_backend")
            or row.get("engine")
            or ""
        )
        if not scalable_probabilistic_scoring_backend(
            scoring_backend
        ) and not resolved_by_hard_constraints(probabilistic_summary):
            failures.append(
                f"{entity_type} latest probabilistic resolution audit used "
                f"{scoring_backend!r} instead of one of "
                f"{sorted(SCALABLE_PROBABILISTIC_SCORING_BACKENDS)!r}"
            )
    return failures


def _probabilistic_run_has_resolution_activity(counts: dict[str, Any]) -> bool:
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
    return any(int(counts.get(key) or 0) > 0 for key in keys)


__all__ = ["resolution_audit_quality_failures"]
