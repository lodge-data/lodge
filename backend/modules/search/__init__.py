"""Search module — schemas + bootstrap + CDC indexer + query service.

9.2 shipped schemas + bootstrap. 9.3 added the document builder
and CDC indexer. 9.4 adds the permission-aware query service. The
endpoints (9.5+) build on this module.
"""

from backend.modules.search.access import accessible_project_ids
from backend.modules.search.analytics import (
    QueryStat,
    SearchAnalyticsSummary,
    log_click,
    log_query,
    summarize,
)
from backend.modules.search.bootstrap import ensure_indices, refresh_alias
from backend.modules.search.documents import build_document
from backend.modules.search.indexer import IndexResult, dispatch_recent_events, index_asset
from backend.modules.search.reindex import (
    KindReindexResult,
    ReindexResult,
    reindex_all,
    reindex_kind,
)
from backend.modules.search.schemas import (
    ASSET_ALIAS,
    INDEX_SETTINGS,
    build_asset_mapping,
    index_name_for,
)
from backend.modules.search.service import (
    SearchFilters,
    SearchHit,
    SearchResult,
    build_query_body,
    query,
)

__all__ = [
    "ASSET_ALIAS",
    "INDEX_SETTINGS",
    "IndexResult",
    "KindReindexResult",
    "QueryStat",
    "ReindexResult",
    "SearchAnalyticsSummary",
    "SearchFilters",
    "SearchHit",
    "SearchResult",
    "accessible_project_ids",
    "build_asset_mapping",
    "build_document",
    "build_query_body",
    "dispatch_recent_events",
    "ensure_indices",
    "index_asset",
    "index_name_for",
    "log_click",
    "log_query",
    "query",
    "refresh_alias",
    "reindex_all",
    "reindex_kind",
    "summarize",
]
