"""Pure ranking math for graph-augmented agent search.

Ported from the research prototype (docs/research/graph-augmented-asset-
retrieval): PageRank, TF-IDF lexical scoring with field weights, 1/2-hop
graph-neighbor boosts, kind-intent boosts, and kind-diversified ranking —
plus Reciprocal Rank Fusion for combining heterogeneous candidate sources
(cosine, BM25, ILIKE ranks are not comparable as raw scores).

Everything here is a pure function over in-memory structures; no sessions.
"""

from __future__ import annotations

import math
import re
import uuid
from collections import Counter, defaultdict
from typing import TYPE_CHECKING, Any, Iterable, Mapping

from backend.modules.assets import AssetKind

if TYPE_CHECKING:
    from backend.modules.search.agent_search.corpus import AssetSearchDocument

AssetKey = tuple[str, uuid.UUID]

_TOKEN_RE = re.compile(r"[a-z0-9]+")
STOPWORDS: frozenset[str] = frozenset(
    {
        "a", "an", "and", "are", "as", "be", "by", "for", "from", "how",
        "in", "is", "it", "me", "of", "on", "or", "should", "the", "to",
        "what", "where", "which", "why", "with",
    }
)
BASE_FIELD_WEIGHTS: Mapping[str, float] = {
    "name": 4.0,
    "tags": 3.0,
    "glossary": 3.0,
    "description": 2.0,
    "schema": 1.8,
    "body": 1.0,
    "comments": 0.7,
}

#: Standard RRF constant — large enough that rank-1 vs rank-2 differences
#: don't dominate, small enough that order still matters.
RRF_K = 60


def query_tokens(query: str) -> tuple[str, ...]:
    return tuple(token for token in tokens(query) if token not in STOPWORDS)


def tokens(text_value: Any) -> tuple[str, ...]:
    return tuple(_TOKEN_RE.findall(str(text_value).lower().replace("_", " ")))


def overlap_score(query_toks: Iterable[str], text_value: str) -> float:
    query_counts = Counter(query_toks)
    text_counts = Counter(tokens(text_value))
    return float(
        sum(min(query_counts[token], text_counts.get(token, 0)) for token in query_counts)
    )


def rrf_fuse(
    rank_lists: Mapping[str, list[AssetKey]],
    *,
    k: int = RRF_K,
) -> tuple[dict[AssetKey, float], dict[AssetKey, set[str]]]:
    """Reciprocal Rank Fusion across named candidate sources.

    Returns (fused_score_by_key, contributing_sources_by_key). Each source's
    list is its own ranking (best first); a key's fused score is the sum of
    1/(k + rank) over the sources that returned it.
    """
    fused: dict[AssetKey, float] = defaultdict(float)
    sources: dict[AssetKey, set[str]] = defaultdict(set)
    for source_name, ranked_keys in rank_lists.items():
        for rank, key in enumerate(ranked_keys):
            fused[key] += 1.0 / (k + rank + 1)
            sources[key].add(source_name)
    return dict(fused), dict(sources)


def phrase_bonus(doc: "AssetSearchDocument", query_toks: tuple[str, ...]) -> float:
    if len(query_toks) < 2:
        return 0.0
    joined = " ".join(query_toks)
    bonus = 0.0
    for field_name, field_value in doc.fields.items():
        normalized = " ".join(tokens(field_value))
        if joined in normalized:
            bonus += BASE_FIELD_WEIGHTS.get(field_name, 1.0) * 2.0
    return bonus


def lexical_scores(
    documents: Iterable["AssetSearchDocument"],
    query_toks: tuple[str, ...],
) -> dict[AssetKey, float]:
    """TF-IDF over weighted fields, computed within the candidate set."""
    docs = tuple(documents)
    tokenized_fields: dict[AssetKey, dict[str, Counter[str]]] = {}
    document_frequency: Counter[str] = Counter()
    for doc in docs:
        fields = {name: Counter(tokens(text)) for name, text in doc.fields.items()}
        tokenized_fields[doc.key] = fields
        seen = {token for counts in fields.values() for token in counts}
        document_frequency.update(seen)

    n_docs = max(len(docs), 1)
    scores: dict[AssetKey, float] = {}
    for doc in docs:
        score = 0.0
        field_counts = tokenized_fields[doc.key]
        for token in query_toks:
            idf = math.log((n_docs + 1) / (document_frequency.get(token, 0) + 0.5)) + 1.0
            for field_name, counts in field_counts.items():
                tf = counts.get(token, 0)
                if tf <= 0:
                    continue
                score += BASE_FIELD_WEIGHTS.get(field_name, 1.0) * idf * (1.0 + math.log(tf))
        score += phrase_bonus(doc, query_toks)
        if score > 0:
            scores[doc.key] = score
    return scores


def page_rank(
    nodes: Iterable[AssetKey],
    graph: Mapping[AssetKey, Mapping[AssetKey, float]],
    *,
    damping: float = 0.85,
    iterations: int = 24,
) -> dict[AssetKey, float]:
    node_list = tuple(nodes)
    if not node_list:
        return {}
    n = len(node_list)
    ranks = {node: 1.0 / n for node in node_list}
    base = (1.0 - damping) / n
    for _ in range(iterations):
        next_ranks = {node: base for node in node_list}
        for node in node_list:
            neighbors = graph.get(node, {})
            total_weight = sum(neighbors.values())
            if total_weight <= 0:
                share = damping * ranks[node] / n
                for target in node_list:
                    next_ranks[target] += share
                continue
            for target, weight in neighbors.items():
                if target in next_ranks:
                    next_ranks[target] += damping * ranks[node] * (weight / total_weight)
        ranks = next_ranks
    return ranks


def graph_boosts(
    base_scores: Mapping[AssetKey, float],
    graph: Mapping[AssetKey, Mapping[AssetKey, float]],
) -> dict[AssetKey, float]:
    """1-hop (x0.32) and 2-hop (x0.08) neighbor lift from scored sources."""
    boosts: dict[AssetKey, float] = defaultdict(float)
    for source, source_score in base_scores.items():
        for neighbor, weight in graph.get(source, {}).items():
            boosts[neighbor] += source_score * weight * 0.32
            for second_hop, second_weight in graph.get(neighbor, {}).items():
                if second_hop == source:
                    continue
                boosts[second_hop] += source_score * weight * second_weight * 0.08
    return dict(boosts)


def intent_boost(kind: str, query_toks: tuple[str, ...]) -> float:
    """Absolute kind-intent boost.

    Prototype constants, tuned against the raw TF-IDF magnitudes that
    ``lexical_scores`` produces (a strong match scores ~20-50, so a full
    intent boost is comparable to one strong lexical match).
    """
    toks = set(query_toks)
    boost = 0.0
    if "transform" in toks and kind == AssetKind.TRANSFORM.value:
        boost += 30.0
    if {"graph", "network", "connecting"} & toks:
        if kind == AssetKind.NETWORK_WORKSPACE.value:
            boost += 45.0
        elif kind == AssetKind.NETWORK_MAPPING.value:
            boost += 25.0
        elif kind == AssetKind.ENTITY.value:
            boost += 8.0
    if "workspace" in toks and kind.endswith("_workspace"):
        boost += 35.0
    if {"dashboard", "summarizes", "summarize", "pivot"} & toks:
        if kind == AssetKind.SPREADSHEET_WORKSPACE.value:
            boost += 18.0
    if {"frozen", "artifact", "cite", "cited", "citation"} & toks:
        if kind == AssetKind.PUBLISHED_DATASET.value:
            boost += 45.0
        elif kind == "report":
            boost += 12.0
    return boost


def diversified_ranking(
    scored: Iterable[tuple[AssetKey, float, tuple[str, ...], str | None]],
    names: Mapping[AssetKey, str],
) -> tuple[tuple[AssetKey, float, tuple[str, ...], str | None], ...]:
    """Greedy ranking with a mild penalty for repeating an already-seen kind."""
    remaining = list(scored)
    ranked: list[tuple[AssetKey, float, tuple[str, ...], str | None]] = []
    seen_kinds: set[str] = set()
    while remaining:
        best_idx = 0
        best_adjusted = float("-inf")
        for idx, item in enumerate(remaining):
            key, score, _, _ = item
            kind_penalty = 0.93 if key[0] in seen_kinds else 1.0
            name_bonus = 0.04 * min(len(tokens(names.get(key, ""))), 8)
            adjusted = (score * kind_penalty) + name_bonus
            if adjusted > best_adjusted:
                best_idx = idx
                best_adjusted = adjusted
        chosen = remaining.pop(best_idx)
        ranked.append(chosen)
        seen_kinds.add(chosen[0][0])
    return tuple(ranked)
