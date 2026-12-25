"""Empirical activation gates for graph-changing resolution runs."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import Any

from backend.models.knowledge.identity_resolution import (
    RESOLUTION_CANDIDATE_AUTO_MERGE,
    RESOLUTION_CANDIDATE_CANNOT_LINK,
    EntityResolutionContract,
)


@dataclass(frozen=True)
class ActivationGateResult:
    status: str
    blocked: bool
    reasons: tuple[str, ...]
    metrics: dict[str, Any]
    config: dict[str, Any]

    def to_metadata(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "blocked": self.blocked,
            "reasons": list(self.reasons),
            "metrics": self.metrics,
            "config": self.config,
        }


def evaluate_activation_gates(
    *,
    contract: EntityResolutionContract,
    run_stats: dict[str, Any],
    action_counts: Counter[str],
    apply_auto_merge: bool,
    audit_metrics: dict[str, Any] | None = None,
) -> ActivationGateResult:
    """Return whether this run may emit accepted merge decisions/revisions.

    Gates are contract data, not source-specific code. Empty config keeps legacy
    default contracts unblocked; source-defined contracts install explicit gates.
    """

    config = dict(contract.activation_gate_config or {})
    metrics = _activation_metrics(
        run_stats=run_stats,
        action_counts=action_counts,
        audit_metrics=audit_metrics,
    )
    if not config:
        return ActivationGateResult(
            status="not_configured",
            blocked=False,
            reasons=(),
            metrics=metrics,
            config={},
        )
    if config.get("enabled") is False:
        return ActivationGateResult(
            status="disabled",
            blocked=False,
            reasons=(),
            metrics=metrics,
            config=config,
        )
    if not apply_auto_merge or metrics["auto_merge_candidates"] == 0:
        return ActivationGateResult(
            status="pass",
            blocked=False,
            reasons=(),
            metrics=metrics,
            config=config,
        )

    reasons: list[str] = []
    _check_max(
        reasons,
        config=config,
        metrics=metrics,
        key="max_auto_merge_candidates",
        metric_key="auto_merge_candidates",
    )
    _check_max(
        reasons,
        config=config,
        metrics=metrics,
        key="max_candidate_pairs_considered",
        metric_key="candidate_pairs_considered",
    )
    _check_max(
        reasons,
        config=config,
        metrics=metrics,
        key="max_duplicate_block_size",
        metric_key="largest_duplicate_block",
    )
    _check_max(
        reasons,
        config=config,
        metrics=metrics,
        key="max_divergent_composite_key_blocks",
        metric_key="divergent_composite_key_blocks",
    )
    _check_max(
        reasons,
        config=config,
        metrics=metrics,
        key="max_divergent_duplicate_block_size",
        metric_key="largest_divergent_duplicate_block",
    )
    _check_max(
        reasons,
        config=config,
        metrics=metrics,
        key="max_hard_identifier_conflicts",
        metric_key="hard_identifier_conflicts",
    )
    _check_max(
        reasons,
        config=config,
        metrics=metrics,
        key="max_cannot_link",
        metric_key="cannot_link_candidates",
    )
    _check_max(
        reasons,
        config=config,
        metrics=metrics,
        key="max_oversized_blocks",
        metric_key="oversized_blocks",
    )
    _check_min(
        reasons,
        config=config,
        metrics=metrics,
        key="min_entity_unique_claim_coverage",
        metric_key="entity_unique_claim_coverage_ratio",
    )
    _check_min(
        reasons,
        config=config,
        metrics=metrics,
        key="min_composite_key_coverage",
        metric_key="composite_key_coverage_ratio",
    )
    _check_min(
        reasons,
        config=config,
        metrics=metrics,
        key="min_source_identity_coverage",
        metric_key="source_identity_coverage_ratio",
    )
    if config.get("fail_on_candidate_truncation") is True and metrics["candidate_truncated"]:
        reasons.append("candidate generation was truncated")

    blocked = bool(reasons)
    return ActivationGateResult(
        status="fail" if blocked else "pass",
        blocked=blocked,
        reasons=tuple(reasons),
        metrics=metrics,
        config=config,
    )


def _activation_metrics(
    *,
    run_stats: dict[str, Any],
    action_counts: Counter[str],
    audit_metrics: dict[str, Any] | None,
) -> dict[str, Any]:
    hard = dict(run_stats.get("hard_identifier") or {})
    composite = dict(run_stats.get("composite_key") or {})
    probabilistic = dict(run_stats.get("probabilistic") or {})
    composite_keys = dict(composite.get("composite_keys") or {})
    largest_composite_block = max(
        (int((item or {}).get("largest_duplicate_block") or 0) for item in composite_keys.values()),
        default=0,
    )
    largest_duplicate_block = max(
        int(hard.get("largest_identifier_block") or 0),
        largest_composite_block,
    )
    divergent_composite_key_blocks = sum(
        int((item or {}).get("non_unique_blocks") or 0) for item in composite_keys.values()
    )
    largest_composite_payload_variants = max(
        (
            int((item or {}).get("largest_payload_variants") or 0)
            for item in composite_keys.values()
        ),
        default=0,
    )
    largest_divergent_duplicate_block = max(
        (
            int((item or {}).get("largest_divergent_duplicate_block") or 0)
            for item in composite_keys.values()
        ),
        default=0,
    )
    largest_exact_duplicate_block = max(
        (
            int((item or {}).get("largest_exact_duplicate_block") or 0)
            for item in composite_keys.values()
        ),
        default=0,
    )
    hard_conflicts = (
        int(hard.get("auto_merge_hard_identifier_conflicts") or 0)
        + int(composite.get("auto_merge_hard_identifier_conflicts") or 0)
        + int(probabilistic.get("auto_merge_hard_identifier_conflicts") or 0)
    )
    blocked_hard_conflicts = (
        int(hard.get("blocked_hard_identifier_conflicts") or 0)
        + int(composite.get("blocked_hard_identifier_conflicts") or 0)
        + int(probabilistic.get("blocked_hard_identifier_conflicts") or 0)
    )
    candidate_pairs_considered = (
        int(hard.get("candidate_pairs") or 0)
        + int(composite.get("candidate_pairs") or 0)
        + int(probabilistic.get("candidate_pairs") or 0)
    )
    metrics: dict[str, Any] = {
        "auto_merge_candidates": int(action_counts.get(RESOLUTION_CANDIDATE_AUTO_MERGE, 0)),
        "cannot_link_candidates": int(action_counts.get(RESOLUTION_CANDIDATE_CANNOT_LINK, 0)),
        "candidate_pairs_considered": candidate_pairs_considered,
        "candidate_truncated": bool(
            hard.get("candidate_pairs_truncated")
            or composite.get("candidate_pairs_truncated")
            or probabilistic.get("candidate_pairs_truncated")
        ),
        "hard_identifier_conflicts": hard_conflicts,
        "blocked_hard_identifier_conflicts": blocked_hard_conflicts,
        "largest_duplicate_block": largest_duplicate_block,
        "largest_divergent_duplicate_block": largest_divergent_duplicate_block,
        "largest_exact_duplicate_block": largest_exact_duplicate_block,
        "divergent_composite_key_blocks": divergent_composite_key_blocks,
        "largest_composite_payload_variants": largest_composite_payload_variants,
        "oversized_blocks": int(probabilistic.get("oversized_blocks") or 0),
    }
    if audit_metrics:
        metrics.update(
            {
                "entity_count": int(audit_metrics.get("entity_count") or 0),
                "entity_unique_claim_coverage_ratio": float(
                    audit_metrics.get("entity_unique_claim_coverage_ratio") or 0.0
                ),
                "composite_key_coverage_ratio": float(
                    audit_metrics.get("composite_key_coverage_ratio") or 0.0
                ),
                "source_identity_coverage_ratio": float(
                    audit_metrics.get("source_identity_coverage_ratio") or 0.0
                ),
            }
        )
    return metrics


def _check_max(
    reasons: list[str],
    *,
    config: dict[str, Any],
    metrics: dict[str, Any],
    key: str,
    metric_key: str,
) -> None:
    if key not in config:
        return
    try:
        limit = int(config[key])
    except (TypeError, ValueError):
        reasons.append(f"{key} is not an integer")
        return
    if int(metrics.get(metric_key) or 0) > limit:
        reasons.append(f"{metric_key} exceeded {key}={limit}")


def _check_min(
    reasons: list[str],
    *,
    config: dict[str, Any],
    metrics: dict[str, Any],
    key: str,
    metric_key: str,
) -> None:
    if key not in config:
        return
    try:
        limit = float(config[key])
    except (TypeError, ValueError):
        reasons.append(f"{key} is not a number")
        return
    value = float(metrics.get(metric_key) or 0.0)
    if value < limit:
        reasons.append(f"{metric_key} below {key}={limit:g}")
