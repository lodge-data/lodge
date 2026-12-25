"""Graph-augmented agent search over Lodge project assets.

Hybrid candidate generation (vector + catalog lexical + name/alias) fused
with Reciprocal Rank Fusion, expanded and re-ranked over the asset/entity
graph, with an exploration record persisted per search. See
docs/architecture/lodge-search.md and
docs/research/graph-augmented-asset-retrieval/.
"""

from backend.modules.search.agent_search.engine import (
    GraphAssetSearchHit,
    GraphAssetSearchOptions,
    GraphAssetSearchOutcome,
    search_graph_assets,
)
from backend.modules.search.agent_search.exploration import (
    cited_sources_from_claims,
    record_exploration,
    summarize_run_exploration,
)

__all__ = [
    "GraphAssetSearchHit",
    "GraphAssetSearchOptions",
    "GraphAssetSearchOutcome",
    "cited_sources_from_claims",
    "record_exploration",
    "summarize_run_exploration",
    "search_graph_assets",
]
