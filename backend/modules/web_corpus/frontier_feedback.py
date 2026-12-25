"""Corpus-derived feedback for web-corpus frontier scoring."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from backend.modules.web_corpus.canonical import BOILERPLATE_PAGE_CLASSES

CONTENT_DUPLICATE_SOURCE_FAMILY_MIN_FETCHES = 75
CONTENT_DUPLICATE_SOURCE_FAMILY_MIN_SHARE = 0.02


@dataclass(frozen=True)
class FrontierFeedback:
    """Generic penalties inferred from prior crawl quality signals."""

    page_class_penalties: dict[str, float] = field(default_factory=dict)
    source_family_penalties: dict[str, float] = field(default_factory=dict)
    reasons: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {
            "page_class_penalties": self.page_class_penalties,
            "source_family_penalties": self.source_family_penalties,
            "reasons": list(self.reasons),
        }


def frontier_feedback_from_report(report: dict[str, Any]) -> FrontierFeedback:
    """Build generic frontier penalties from a corpus report payload."""

    quality = dict(report.get("quality_summary") or {})
    canonical = dict(report.get("canonical_summary") or {})
    page_class_penalties = _page_class_penalties(canonical, quality)
    source_family_penalties = _source_family_penalties(canonical)
    reasons: list[str] = []
    if page_class_penalties:
        reasons.append("duplicate_page_class_feedback")
    if source_family_penalties:
        reasons.append("duplicate_source_family_feedback")
    return FrontierFeedback(
        page_class_penalties=page_class_penalties,
        source_family_penalties=source_family_penalties,
        reasons=tuple(reasons),
    )


def apply_frontier_feedback(
    *,
    score: float,
    source_family: str,
    page_class: str,
    feedback: FrontierFeedback | None,
) -> tuple[float, dict[str, Any]]:
    if feedback is None:
        return score, {}

    page_class_penalty = feedback.page_class_penalties.get(page_class, 0.0)
    source_family_penalty = feedback.source_family_penalties.get(source_family, 0.0)
    penalty = min(0.65, page_class_penalty + source_family_penalty)
    if penalty <= 0:
        return score, {}

    adjusted = max(0.0, min(1.0, score - penalty))
    return adjusted, {
        "feedback_penalty": round(penalty, 4),
        "feedback_page_class_penalty": round(page_class_penalty, 4),
        "feedback_source_family_penalty": round(source_family_penalty, 4),
        "feedback_original_score": score,
        "feedback_reasons": list(feedback.reasons),
    }


def _page_class_penalties(
    canonical: dict[str, Any],
    quality: dict[str, Any],
) -> dict[str, float]:
    duplicate_fetch_counts = {
        str(page_class): int(count)
        for page_class, count in dict(
            canonical.get("title_duplicate_fetch_page_class_counts") or {}
        ).items()
    }
    boilerplate_share = float(quality.get("boilerplate_title_duplicate_share") or 0.0)
    penalties: dict[str, float] = {}
    for page_class, duplicate_fetches in duplicate_fetch_counts.items():
        if duplicate_fetches < 25:
            continue
        if page_class in BOILERPLATE_PAGE_CLASSES:
            penalties[page_class] = min(0.35, 0.08 + boilerplate_share * 0.22)
    return penalties


def _source_family_penalties(canonical: dict[str, Any]) -> dict[str, float]:
    penalties: dict[str, float] = {}
    content_duplicate_counts = {
        str(source_family): int(count)
        for source_family, count in dict(
            canonical.get("content_title_duplicate_fetch_source_family_counts") or {}
        ).items()
    }
    content_duplicate_total = sum(content_duplicate_counts.values())
    if content_duplicate_total > 0:
        for source_family, duplicate_fetches in content_duplicate_counts.items():
            duplicate_share = duplicate_fetches / content_duplicate_total
            if duplicate_fetches < CONTENT_DUPLICATE_SOURCE_FAMILY_MIN_FETCHES:
                continue
            if duplicate_share < CONTENT_DUPLICATE_SOURCE_FAMILY_MIN_SHARE:
                continue
            penalties[source_family] = max(
                penalties.get(source_family, 0.0),
                min(0.18, 0.04 + duplicate_share * 0.28),
            )

    for cluster in canonical.get("top_boilerplate_title_clusters") or []:
        if not isinstance(cluster, dict):
            continue
        size = int(cluster.get("size") or 0)
        if size < 25:
            continue
        source_family_count = int(cluster.get("source_family_count") or 0)
        if source_family_count > 5:
            continue
        for family in cluster.get("source_families") or []:
            key = str(family)
            penalties[key] = max(penalties.get(key, 0.0), min(0.20, size / 2_500))
    return penalties


__all__ = [
    "FrontierFeedback",
    "apply_frontier_feedback",
    "frontier_feedback_from_report",
]
