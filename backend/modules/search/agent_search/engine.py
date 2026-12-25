"""Orchestrator for graph-augmented agent search.

Flow: hybrid candidates (RRF-fused) -> candidate-scoped graph ->
graph-neighbor lift + PageRank centrality + kind intent -> diversified
ranking -> hits with locators, signals, adjacent assets, and source_refs.

Scoring model: the candidate-set TF-IDF lexical score is the base relevance
magnitude (the prototype's benchmarked formula, same field weights, same
scale), and the RRF fusion of the heterogeneous candidate sources (vector,
OpenSearch, name/content match) adds a bounded agreement lift scaled to the
lexical range — so a pure-semantic hit with no token overlap still ranks,
but rank fusion can't flatten the magnitude separation TF-IDF provides.
Graph, centrality, and intent boosts keep the prototype's absolute
constants, which were tuned against exactly these magnitudes.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any, Mapping

from sqlmodel import Session

from backend.core.agent._source_refs import source_ref
from backend.core.agent.authorized_tools import agent_principal
from backend.core.auth.base import AuthUser
from backend.core.authz.resolver import resolve_project_authz
from backend.core.embeddings.base import EmbeddingProvider
from backend.core.vectors.base import VectorStore
from backend.models.projects.projects import Project
from backend.modules.search.agent_search.candidates import gather_candidates
from backend.modules.search.agent_search.corpus import build_asset_documents
from backend.modules.search.agent_search.graph import (
    add_edges_within,
    adjacent_asset_payload,
    load_candidate_graph,
)
from backend.modules.search.agent_search.locators import best_locator
from backend.modules.search.agent_search.ranking import (
    AssetKey,
    diversified_ranking,
    graph_boosts,
    intent_boost,
    lexical_scores,
    page_rank,
    query_tokens,
    rrf_fuse,
)
from backend.modules.search.agent_search.visibility import govern_entity_documents, visible_keys

#: PageRank centrality is a tie-breaker, not a relevance signal (prototype
#: constant: 0.25 absolute against TF-IDF scores of ~20-50).
_CENTRALITY_BOOST = 0.25
#: How much base relevance full multi-source agreement contributes, as a
#: fraction of the strongest lexical score in the candidate set. Large
#: enough that a pure-semantic vector hit with no token overlap stays
#: visible in the top-k; small enough that rank agreement cannot outvote
#: the TF-IDF magnitude separation (see the ablation in
#: docs/research/graph-augmented-asset-retrieval/benchmark.md).
_RRF_SCALE = 0.25
_CORPUS_LEXICAL_SOURCE = "lexical"


@dataclass(frozen=True)
class GraphAssetSearchOptions:
    top_k: int = 10
    include_archived: bool = False
    include_neighbors: bool = True
    include_graph_centrality: bool = True
    include_kind_intent: bool = True
    include_vector: bool = True
    include_opensearch: bool = True
    include_name_match: bool = True
    kind_filter: tuple[str, ...] = ()
    table_sample_rows: int = 20
    max_seed_assets: int = 150
    max_hydrated_assets: int = 1000


#: How many ranked neighbours the visibility check reads per hydration slot.
_VISIBILITY_SHORTLIST_FACTOR = 4


@dataclass(frozen=True)
class GraphAssetSearchHit:
    kind: str
    asset_id: uuid.UUID
    name: str
    description: str
    score: float
    locator: Mapping[str, Any] | None
    signals: tuple[str, ...]
    introduced_by: str | None
    adjacent_assets: tuple[dict[str, str], ...] = ()

    def as_agent_result(self) -> dict[str, Any]:
        locator = dict(self.locator) if self.locator is not None else None
        return {
            "kind": self.kind,
            "asset_id": str(self.asset_id),
            "name": self.name,
            "description": self.description,
            "score": round(self.score, 4),
            "locator": locator,
            "signals": list(self.signals),
            "introduced_by": self.introduced_by,
            "adjacent_assets": list(self.adjacent_assets),
            "source_refs": [
                source_ref(
                    kind=self.kind,
                    asset_id=self.asset_id,
                    locator=dict(locator) if locator is not None else None,
                    label=self.name or f"{self.kind}:{self.asset_id}",
                    edge_type="cites",
                )
            ],
        }


@dataclass(frozen=True)
class GraphAssetSearchOutcome:
    hits: tuple[GraphAssetSearchHit, ...]
    frontier: tuple[GraphAssetSearchHit, ...]
    source_counts: dict[str, int]


def search_graph_assets(
    session: Session,
    *,
    project_id: uuid.UUID,
    query: str,
    user_id: uuid.UUID,
    is_admin: bool = False,
    auth_user: AuthUser | None = None,
    options: GraphAssetSearchOptions | None = None,
    embedder: EmbeddingProvider | None = None,
    vectors: VectorStore | None = None,
    vector_results: list[tuple[str, list[Any]]] | None = None,
) -> GraphAssetSearchOutcome:
    """Ranked project assets via hybrid candidates + graph signals.

    ``hits`` is the top_k slice; ``frontier`` is the full ranked frontier
    (everything that scored, capped at 50) for the exploration record.
    """
    options = options or GraphAssetSearchOptions()
    empty = GraphAssetSearchOutcome(hits=(), frontier=(), source_counts={})
    project = session.get(Project, project_id)
    if project is None:
        return empty
    auth_user = agent_principal(session, user_id, auth_user)
    project_authz = resolve_project_authz(session, project_id, auth_user)
    if project_authz is None or "asset.read.metadata" not in project_authz.capabilities:
        return empty

    query_toks = query_tokens(query)
    if not query_toks:
        return empty

    pool = gather_candidates(
        session,
        project_id=project_id,
        tenant_id=project.tenant_id,
        user_id=user_id,
        is_admin=is_admin,
        query=query,
        query_toks=query_toks,
        embedder=embedder,
        vectors=vectors,
        include_vector=options.include_vector,
        include_opensearch=options.include_opensearch,
        include_name_match=options.include_name_match,
        vector_results=vector_results,
    )
    allowed_kinds = set(options.kind_filter)
    candidate_keys = _cap_seed_keys(pool.rank_lists, pool.keys, options.max_seed_assets)
    if allowed_kinds:
        candidate_keys = {key for key in candidate_keys if key[0] in allowed_kinds}
    candidate_keys = visible_keys(session, project, auth_user, project_authz, candidate_keys)
    if not candidate_keys:
        return empty

    use_graph = options.include_neighbors or options.include_graph_centrality
    graph, neighbor_keys = (
        load_candidate_graph(session, project_id, candidate_keys, tenant_id=project.tenant_id)
        if use_graph
        else ({key: {} for key in candidate_keys}, set())
    )
    if allowed_kinds:
        neighbor_keys = {key for key in neighbor_keys if key[0] in allowed_kinds}
    neighbor_budget = max(0, options.max_hydrated_assets - len(candidate_keys))
    # Shortlist before the visibility check so it reads a bounded set; the
    # final cap below still fills the budget when some are withheld.
    neighbor_keys = _cap_neighbor_keys(
        graph, candidate_keys, neighbor_keys, neighbor_budget * _VISIBILITY_SHORTLIST_FACTOR
    )
    neighbor_keys = visible_keys(session, project, auth_user, project_authz, neighbor_keys)
    neighbor_keys = _cap_neighbor_keys(graph, candidate_keys, neighbor_keys, neighbor_budget)
    if use_graph:
        add_edges_within(
            session,
            project_id,
            graph,
            candidate_keys | neighbor_keys,
            tenant_id=project.tenant_id,
        )

    documents = build_asset_documents(
        session,
        project_id,
        candidate_keys | neighbor_keys,
        include_archived=options.include_archived,
        table_sample_rows=options.table_sample_rows,
        tenant_id=project.tenant_id,
    )
    documents = govern_entity_documents(session, project_id, documents)
    # Raw indexes may match a withheld field. Only governed text may contribute
    # entity relevance, and denied nodes must not influence graph adjacency.
    entity_scores = lexical_scores(
        (doc for key, doc in documents.items() if key[0] == "entity"), query_toks
    )
    documents = {
        key: doc
        for key, doc in documents.items()
        if key[0] != "entity" or key in neighbor_keys or entity_scores.get(key, 0) > 0
    }
    graph = {
        key: {neighbor: weight for neighbor, weight in edges.items() if neighbor in documents}
        for key, edges in graph.items()
        if key in documents
    }
    # Hydration is the project/archived fail-closed boundary: anything that
    # didn't hydrate is dropped from ranking entirely.
    candidate_keys &= set(documents)
    if not candidate_keys:
        return empty

    rank_lists = {
        name: [key for key in ranked if key in documents and key[0] != "entity"]
        for name, ranked in pool.rank_lists.items()
    }
    corpus_lex = lexical_scores((documents[key] for key in candidate_keys), query_toks)
    rrf_scores, rrf_sources = rrf_fuse(rank_lists)
    max_lex = max(corpus_lex.values(), default=0.0)
    max_rrf = max(rrf_scores.values(), default=0.0) or 1.0
    # When nothing in the candidate set matches lexically (pure-semantic
    # queries) the RRF lift becomes the whole base; anchor it at the
    # magnitude one strong lexical match would have.
    rrf_anchor = max_lex or 30.0

    base_scores: dict[AssetKey, float] = {}
    for key in set(documents):
        lex = corpus_lex.get(key, 0.0)
        agreement = rrf_scores.get(key, 0.0) / max_rrf
        base = lex + _RRF_SCALE * rrf_anchor * agreement
        if base > 0:
            base_scores[key] = base

    boosts = graph_boosts(base_scores, graph) if options.include_neighbors else {}
    centrality = page_rank(set(documents), graph) if options.include_graph_centrality else {}
    max_rank = max(centrality.values(), default=0.0) or 1.0

    scored: list[tuple[AssetKey, float, tuple[str, ...], str | None]] = []
    for key in set(documents):
        base = base_scores.get(key, 0.0)
        graph_boost = boosts.get(key, 0.0)
        centrality_boost = (
            _CENTRALITY_BOOST * (centrality.get(key, 0.0) / max_rank)
            if options.include_graph_centrality
            else 0.0
        )
        kind_intent_boost = intent_boost(key[0], query_toks) if options.include_kind_intent else 0.0
        score = base + graph_boost + centrality_boost + kind_intent_boost
        if score <= 0.001:
            continue
        signals: list[str] = sorted(rrf_sources.get(key, set()))
        if corpus_lex.get(key, 0.0) > 0:
            signals.append(_CORPUS_LEXICAL_SOURCE)
        introduced_by = None
        if graph_boost > 0:
            if base == 0:
                signals.append("graph_expansion")
                introduced_by = "graph_expansion"
            else:
                signals.append("graph_neighbor_boost")
        if centrality_boost > 0:
            signals.append("graph_centrality")
        if kind_intent_boost > 0:
            signals.append("kind_intent")
        scored.append((key, score, tuple(sorted(signals)), introduced_by))

    names = {key: doc.name for key, doc in documents.items()}
    ranked = diversified_ranking(scored, names)

    def _hit(item: tuple[AssetKey, float, tuple[str, ...], str | None]) -> GraphAssetSearchHit:
        key, score, signals, introduced_by = item
        doc = documents[key]
        # The corpus locator sees the full asset (all chunks, columns,
        # sections) and emits canonical refs (chunk_ref over chunk_index),
        # so it wins over the candidate source's partial hint.
        locator = best_locator(doc, query_toks)
        if locator is None and key[0] != "entity":
            locator = pool.locator_hints.get(key)
        return GraphAssetSearchHit(
            kind=key[0],
            asset_id=key[1],
            name=doc.name,
            description=doc.description,
            score=score,
            locator=locator,
            signals=signals,
            introduced_by=introduced_by,
            adjacent_assets=adjacent_asset_payload(key, graph, names),
        )

    frontier = tuple(_hit(item) for item in ranked[:50])
    top_k = max(1, min(options.top_k, 50))
    return GraphAssetSearchOutcome(
        hits=frontier[:top_k],
        frontier=frontier,
        source_counts={
            **{name: len(keys) for name, keys in rank_lists.items()},
            **({_CORPUS_LEXICAL_SOURCE: len(corpus_lex)} if corpus_lex else {}),
            "graph_expansion": sum(1 for item in ranked if item[3] == "graph_expansion"),
        },
    )


def _cap_seed_keys(
    rank_lists: Mapping[str, list[AssetKey]],
    keys: set[AssetKey],
    max_seed_assets: int,
) -> set[AssetKey]:
    if max_seed_assets <= 0 or len(keys) <= max_seed_assets:
        return set(keys)
    fused, _sources = rrf_fuse(rank_lists)
    ranked = sorted(
        keys,
        key=lambda key: fused.get(key, 0.0),
        reverse=True,
    )
    return set(ranked[:max_seed_assets])


def _cap_neighbor_keys(
    graph: Mapping[AssetKey, Mapping[AssetKey, float]],
    seed_keys: set[AssetKey],
    neighbor_keys: set[AssetKey],
    max_neighbors: int,
) -> set[AssetKey]:
    if max_neighbors <= 0:
        return set()
    if len(neighbor_keys) <= max_neighbors:
        return set(neighbor_keys)
    scores: dict[AssetKey, float] = {}
    for seed in seed_keys:
        for neighbor, weight in graph.get(seed, {}).items():
            if neighbor in neighbor_keys:
                scores[neighbor] = scores.get(neighbor, 0.0) + weight
    ranked = sorted(
        neighbor_keys,
        key=lambda key: (scores.get(key, 0.0), key[0], str(key[1])),
        reverse=True,
    )
    return set(ranked[:max_neighbors])
