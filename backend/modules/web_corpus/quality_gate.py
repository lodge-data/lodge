"""Quality gates for web corpus campaign readiness."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from backend.modules.web_corpus.reporting import WebCorpusReport


@dataclass(frozen=True)
class WebCorpusQualityGateConfig:
    min_successful_fetches: int = 0
    min_fetched_hosts: int = 0
    min_classifications: int = 0
    min_reviewed: int = 0
    min_action_accuracy: float = 0.0
    min_label_precision: float = 0.0
    min_label_recall: float = 0.0
    min_materialized_assets: int = 0
    max_top_host_successful_fetch_share: float = 1.0


@dataclass(frozen=True)
class WebCorpusQualityGateResult:
    passed: bool
    metrics: dict[str, int | float]
    failures: dict[str, dict[str, int | float]] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "metrics": self.metrics,
            "failures": self.failures,
        }


def evaluate_quality_gate(
    report: WebCorpusReport,
    config: WebCorpusQualityGateConfig,
) -> WebCorpusQualityGateResult:
    review = report.review_metrics
    metrics: dict[str, int | float] = {
        "successful_fetches": int(report.totals.get("successful_fetches", 0)),
        "fetched_hosts": report.fetched_host_count,
        "classifications": int(report.totals.get("classifications", 0)),
        "reviewed": int(review.get("reviewed_count", 0)),
        "action_accuracy": float(review.get("action_accuracy", 0.0)),
        "label_precision": float(review.get("label_precision", 0.0)),
        "label_recall": float(review.get("label_recall", 0.0)),
        "materialized_assets": int(report.totals.get("materialized_assets", 0)),
        "top_host_successful_fetch_share": report.top_host_successful_fetch_share,
    }
    thresholds: dict[str, int | float] = {
        "successful_fetches": config.min_successful_fetches,
        "fetched_hosts": config.min_fetched_hosts,
        "classifications": config.min_classifications,
        "reviewed": config.min_reviewed,
        "action_accuracy": config.min_action_accuracy,
        "label_precision": config.min_label_precision,
        "label_recall": config.min_label_recall,
        "materialized_assets": config.min_materialized_assets,
    }
    failures: dict[str, dict[str, int | float]] = {}
    for key, threshold in thresholds.items():
        value = metrics[key]
        if value < threshold:
            failures[key] = {"actual": value, "required": threshold}
    share = metrics["top_host_successful_fetch_share"]
    if share > config.max_top_host_successful_fetch_share:
        failures["top_host_successful_fetch_share"] = {
            "actual": share,
            "required": config.max_top_host_successful_fetch_share,
        }
    return WebCorpusQualityGateResult(
        passed=not failures,
        metrics=metrics,
        failures=failures,
    )


__all__ = [
    "WebCorpusQualityGateConfig",
    "WebCorpusQualityGateResult",
    "evaluate_quality_gate",
]
