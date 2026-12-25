"""Search benchmark judgments and metric evaluation.

The benchmark layer is intentionally independent of OpenSearch, pgvector,
and the agent loop. Search implementations emit ranked hits; fixture
judgments describe which asset/locator pairs are relevant. This module
turns both into deterministic metrics so ranking changes can be compared
without needing a live seeded project in the first iteration.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping

Locator = Mapping[str, Any]


@dataclass(frozen=True)
class RelevantResult:
    kind: str
    asset_ref: str
    grade: int = 1
    locator: Locator | None = None


@dataclass(frozen=True)
class ForbiddenResult:
    asset_ref: str
    kind: str | None = None
    locator: Locator | None = None
    reason: str = ""


@dataclass(frozen=True)
class QueryJudgment:
    id: str
    query: str
    relevant: tuple[RelevantResult, ...]
    context: Mapping[str, Any] = field(default_factory=dict)
    must_not_return: tuple[ForbiddenResult, ...] = ()


@dataclass(frozen=True)
class SearchBenchmarkHit:
    kind: str
    asset_ref: str
    locator: Locator | None = None
    score: float | None = None
    signals: tuple[str, ...] = ()
    introduced_by: str | None = None
    source_ref_resolved: bool | None = None


@dataclass(frozen=True)
class QueryMetric:
    query_id: str
    asset_recall_at_k: dict[int, float]
    locator_recall_at_k: dict[int, float | None]
    precision_at_k: dict[int, float]
    ndcg_at_k: dict[int, float]
    reciprocal_rank: float
    neighbor_precision: float | None
    unauthorized_hits: int
    returned_hits: int
    citation_resolved: int
    citation_checked: int
    best_relevant_kinds: tuple[str, ...]


@dataclass(frozen=True)
class BenchmarkReport:
    query_count: int
    k_values: tuple[int, ...]
    asset_recall_at_k: dict[int, float]
    locator_recall_at_k: dict[int, float | None]
    precision_at_k: dict[int, float]
    ndcg_at_k: dict[int, float]
    mean_reciprocal_rank: float
    neighbor_precision: float | None
    unauthorized_hit_rate: float
    citation_resolution_rate: float | None
    cross_kind_recall_at_k: dict[int, dict[str, float]]
    per_query: tuple[QueryMetric, ...]


def load_judgments(path: str | Path) -> tuple[QueryJudgment, ...]:
    """Load query judgments from a JSON array."""
    raw = json.loads(Path(path).read_text())
    if not isinstance(raw, list):
        raise ValueError("benchmark judgments must be a JSON array")
    return tuple(_parse_judgment(item) for item in raw)


def load_run(path: str | Path) -> dict[str, tuple[SearchBenchmarkHit, ...]]:
    """Load ranked search hits keyed by query id.

    Accepted shapes:

    ``{"q1": [{...}, ...]}``
        Compact mapping form.

    ``[{"query_id": "q1", "hits": [{...}]}]``
        Append-friendly list form.
    """
    raw = json.loads(Path(path).read_text())
    if isinstance(raw, dict):
        return {str(qid): tuple(_parse_hit(item) for item in hits) for qid, hits in raw.items()}
    if isinstance(raw, list):
        out: dict[str, tuple[SearchBenchmarkHit, ...]] = {}
        for item in raw:
            if not isinstance(item, dict):
                raise ValueError("benchmark run entries must be objects")
            qid = str(item.get("query_id") or "")
            if not qid:
                raise ValueError("benchmark run entry missing query_id")
            hits = item.get("hits", [])
            out[qid] = tuple(_parse_hit(hit) for hit in hits)
        return out
    raise ValueError("benchmark run must be a JSON object or array")


def evaluate_search_run(
    judgments: Iterable[QueryJudgment],
    results_by_query: Mapping[str, Iterable[SearchBenchmarkHit]],
    *,
    k_values: Iterable[int] = (1, 5, 10),
) -> BenchmarkReport:
    """Evaluate ranked search hits against fixed query judgments."""
    ks = tuple(sorted({int(k) for k in k_values if int(k) > 0}))
    if not ks:
        raise ValueError("k_values must contain at least one positive integer")

    per_query: list[QueryMetric] = []
    for judgment in judgments:
        hits = tuple(results_by_query.get(judgment.id, ()))
        per_query.append(evaluate_query(judgment, hits, k_values=ks))

    query_count = len(per_query)
    if query_count == 0:
        return BenchmarkReport(
            query_count=0,
            k_values=ks,
            asset_recall_at_k={k: 0.0 for k in ks},
            locator_recall_at_k={k: None for k in ks},
            precision_at_k={k: 0.0 for k in ks},
            ndcg_at_k={k: 0.0 for k in ks},
            mean_reciprocal_rank=0.0,
            neighbor_precision=None,
            unauthorized_hit_rate=0.0,
            citation_resolution_rate=None,
            cross_kind_recall_at_k={k: {} for k in ks},
            per_query=(),
        )

    total_returned = sum(q.returned_hits for q in per_query)
    total_unauthorized = sum(q.unauthorized_hits for q in per_query)
    citation_checked = sum(q.citation_checked for q in per_query)
    citation_resolved = sum(q.citation_resolved for q in per_query)
    neighbor_values = [q.neighbor_precision for q in per_query if q.neighbor_precision is not None]

    return BenchmarkReport(
        query_count=query_count,
        k_values=ks,
        asset_recall_at_k={k: _mean(q.asset_recall_at_k[k] for q in per_query) for k in ks},
        locator_recall_at_k={
            k: _mean_optional(q.locator_recall_at_k[k] for q in per_query) for k in ks
        },
        precision_at_k={k: _mean(q.precision_at_k[k] for q in per_query) for k in ks},
        ndcg_at_k={k: _mean(q.ndcg_at_k[k] for q in per_query) for k in ks},
        mean_reciprocal_rank=_mean(q.reciprocal_rank for q in per_query),
        neighbor_precision=_mean(neighbor_values) if neighbor_values else None,
        unauthorized_hit_rate=(
            total_unauthorized / total_returned if total_returned > 0 else 0.0
        ),
        citation_resolution_rate=(
            citation_resolved / citation_checked if citation_checked > 0 else None
        ),
        cross_kind_recall_at_k=_cross_kind_recall(per_query, ks),
        per_query=tuple(per_query),
    )


def evaluate_query(
    judgment: QueryJudgment,
    hits: Iterable[SearchBenchmarkHit],
    *,
    k_values: Iterable[int] = (1, 5, 10),
) -> QueryMetric:
    """Evaluate one ranked hit list against one judgment."""
    ks = tuple(sorted({int(k) for k in k_values if int(k) > 0}))
    ranked_hits = _dedupe_hits(tuple(hits))
    relevant = tuple(r for r in judgment.relevant if r.grade > 0)
    relevant_assets = {(r.kind, r.asset_ref) for r in relevant}
    relevant_locators = tuple(r for r in relevant if r.locator is not None)
    best_grade = max((r.grade for r in relevant), default=0)
    best_relevant_kinds = tuple(sorted({r.kind for r in relevant if r.grade == best_grade}))

    grades_by_rank = [_grade_for_hit(hit, relevant) for hit in ranked_hits]
    first_relevant_rank = next(
        (idx + 1 for idx, grade in enumerate(grades_by_rank) if grade > 0),
        None,
    )
    reciprocal_rank = 0.0 if first_relevant_rank is None else 1.0 / first_relevant_rank

    max_k = max(ks)
    scored_window = ranked_hits[:max_k]
    unauthorized_hits = sum(
        1 for hit in scored_window if _matches_forbidden(hit, judgment.must_not_return)
    )
    citation_checked = sum(1 for hit in scored_window if hit.source_ref_resolved is not None)
    citation_resolved = sum(1 for hit in scored_window if hit.source_ref_resolved is True)

    graph_hits = [
        (hit, grade)
        for hit, grade in zip(scored_window, grades_by_rank[:max_k])
        if _is_graph_expanded(hit)
    ]
    neighbor_precision = None
    if graph_hits:
        neighbor_precision = sum(1 for _, grade in graph_hits if grade > 0) / len(graph_hits)

    return QueryMetric(
        query_id=judgment.id,
        asset_recall_at_k={
            k: _asset_recall_at_k(ranked_hits, relevant_assets, k) for k in ks
        },
        locator_recall_at_k={
            k: _locator_recall_at_k(ranked_hits, relevant_locators, k) for k in ks
        },
        precision_at_k={k: _precision_at_k(grades_by_rank, k) for k in ks},
        ndcg_at_k={k: _ndcg_at_k(grades_by_rank, [r.grade for r in relevant], k) for k in ks},
        reciprocal_rank=reciprocal_rank,
        neighbor_precision=neighbor_precision,
        unauthorized_hits=unauthorized_hits,
        returned_hits=len(scored_window),
        citation_resolved=citation_resolved,
        citation_checked=citation_checked,
        best_relevant_kinds=best_relevant_kinds,
    )


def graph_lift(
    graph_report: BenchmarkReport,
    baseline_report: BenchmarkReport,
    *,
    metric: str = "ndcg_at_k",
    k: int = 10,
) -> float:
    """Return the graph run's improvement over a baseline metric."""
    graph_values = getattr(graph_report, metric)
    baseline_values = getattr(baseline_report, metric)
    if not isinstance(graph_values, dict) or not isinstance(baseline_values, dict):
        raise ValueError(f"metric {metric!r} is not keyed by k")
    return float(graph_values[k]) - float(baseline_values[k])


def _parse_judgment(raw: Any) -> QueryJudgment:
    if not isinstance(raw, dict):
        raise ValueError("benchmark judgment entries must be objects")
    relevant = tuple(_parse_relevant(item) for item in raw.get("relevant", []))
    if not relevant:
        raise ValueError("benchmark judgment must include at least one relevant result")
    return QueryJudgment(
        id=str(raw.get("id") or ""),
        query=str(raw.get("query") or ""),
        context=dict(raw.get("context", {}) or {}),
        relevant=relevant,
        must_not_return=tuple(_parse_forbidden(item) for item in raw.get("must_not_return", [])),
    )


def _parse_relevant(raw: Any) -> RelevantResult:
    if not isinstance(raw, dict):
        raise ValueError("relevant result entries must be objects")
    return RelevantResult(
        kind=str(raw["kind"]),
        asset_ref=str(raw["asset_ref"]),
        locator=_locator_or_none(raw.get("locator")),
        grade=int(raw.get("grade", 1)),
    )


def _parse_forbidden(raw: Any) -> ForbiddenResult:
    if not isinstance(raw, dict):
        raise ValueError("forbidden result entries must be objects")
    return ForbiddenResult(
        kind=str(raw["kind"]) if raw.get("kind") is not None else None,
        asset_ref=str(raw["asset_ref"]),
        locator=_locator_or_none(raw.get("locator")),
        reason=str(raw.get("reason") or ""),
    )


def _parse_hit(raw: Any) -> SearchBenchmarkHit:
    if not isinstance(raw, dict):
        raise ValueError("search hit entries must be objects")
    return SearchBenchmarkHit(
        kind=str(raw["kind"]),
        asset_ref=str(raw["asset_ref"]),
        locator=_locator_or_none(raw.get("locator")),
        score=float(raw["score"]) if raw.get("score") is not None else None,
        signals=tuple(str(signal) for signal in raw.get("signals", []) or ()),
        introduced_by=str(raw["introduced_by"]) if raw.get("introduced_by") is not None else None,
        source_ref_resolved=raw.get("source_ref_resolved"),
    )


def _locator_or_none(raw: Any) -> Locator | None:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError("locator must be an object")
    return dict(raw)


def _dedupe_hits(hits: tuple[SearchBenchmarkHit, ...]) -> tuple[SearchBenchmarkHit, ...]:
    seen: set[tuple[str, str, str]] = set()
    out: list[SearchBenchmarkHit] = []
    for hit in hits:
        key = (hit.kind, hit.asset_ref, _locator_key(hit.locator))
        if key in seen:
            continue
        seen.add(key)
        out.append(hit)
    return tuple(out)


def _asset_recall_at_k(
    hits: tuple[SearchBenchmarkHit, ...],
    relevant_assets: set[tuple[str, str]],
    k: int,
) -> float:
    return float(any((hit.kind, hit.asset_ref) in relevant_assets for hit in hits[:k]))


def _locator_recall_at_k(
    hits: tuple[SearchBenchmarkHit, ...],
    relevant_locators: tuple[RelevantResult, ...],
    k: int,
) -> float | None:
    if not relevant_locators:
        return None
    for hit in hits[:k]:
        if any(_matches_relevant_locator(hit, expected) for expected in relevant_locators):
            return 1.0
    return 0.0


def _precision_at_k(grades_by_rank: list[int], k: int) -> float:
    return sum(1 for grade in grades_by_rank[:k] if grade > 0) / k


def _ndcg_at_k(grades_by_rank: list[int], ideal_grades: list[int], k: int) -> float:
    dcg = _dcg(grades_by_rank[:k])
    ideal = _dcg(sorted((grade for grade in ideal_grades if grade > 0), reverse=True)[:k])
    if ideal == 0:
        return 0.0
    return dcg / ideal


def _dcg(grades: Iterable[int]) -> float:
    return sum((2**grade - 1) / math.log2(idx + 2) for idx, grade in enumerate(grades))


def _grade_for_hit(hit: SearchBenchmarkHit, relevant: tuple[RelevantResult, ...]) -> int:
    grades = [
        expected.grade
        for expected in relevant
        if hit.kind == expected.kind
        and hit.asset_ref == expected.asset_ref
        and (expected.locator is None or _locators_equal(hit.locator, expected.locator))
    ]
    return max(grades, default=0)


def _matches_relevant_locator(hit: SearchBenchmarkHit, expected: RelevantResult) -> bool:
    return (
        hit.kind == expected.kind
        and hit.asset_ref == expected.asset_ref
        and expected.locator is not None
        and _locators_equal(hit.locator, expected.locator)
    )


def _matches_forbidden(
    hit: SearchBenchmarkHit,
    forbidden: tuple[ForbiddenResult, ...],
) -> bool:
    for item in forbidden:
        if item.kind is not None and hit.kind != item.kind:
            continue
        if hit.asset_ref != item.asset_ref:
            continue
        if item.locator is not None and not _locators_equal(hit.locator, item.locator):
            continue
        return True
    return False


def _is_graph_expanded(hit: SearchBenchmarkHit) -> bool:
    return hit.introduced_by == "graph_expansion" or "graph_expansion" in hit.signals


def _locators_equal(left: Locator | None, right: Locator | None) -> bool:
    return _locator_key(left) == _locator_key(right)


def _locator_key(locator: Locator | None) -> str:
    if locator is None:
        return ""
    return json.dumps(locator, sort_keys=True, separators=(",", ":"))


def _mean(values: Iterable[float]) -> float:
    vals = list(values)
    return sum(vals) / len(vals) if vals else 0.0


def _mean_optional(values: Iterable[float | None]) -> float | None:
    vals = [value for value in values if value is not None]
    return sum(vals) / len(vals) if vals else None


def _cross_kind_recall(
    per_query: list[QueryMetric],
    k_values: tuple[int, ...],
) -> dict[int, dict[str, float]]:
    out: dict[int, dict[str, float]] = {}
    kinds = sorted({kind for query in per_query for kind in query.best_relevant_kinds})
    for k in k_values:
        out[k] = {}
        for kind in kinds:
            queries = [q for q in per_query if kind in q.best_relevant_kinds]
            if not queries:
                continue
            out[k][kind] = _mean(q.asset_recall_at_k[k] for q in queries)
    return out


__all__ = [
    "BenchmarkReport",
    "ForbiddenResult",
    "QueryJudgment",
    "QueryMetric",
    "RelevantResult",
    "SearchBenchmarkHit",
    "evaluate_query",
    "evaluate_search_run",
    "graph_lift",
    "load_judgments",
    "load_run",
]
