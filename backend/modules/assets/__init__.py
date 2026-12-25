"""Asset kind registry.

Canonical catalog of user-facing asset kinds (documents, data tables,
entities, network mappings, workspaces, and published datasets) plus display
and routing metadata. Downstream features — the
project workspace view, lineage graph, search index, admin catalog —
consume this registry instead of hard-coding per-kind logic, so adding
a new asset kind only requires extending the enum and the metadata map.
"""

from backend.modules.assets.descriptor import (
    AssetDescriptor,
    AssetLiveAttachment,
    AssetTagView,
    AssetThumbnailHint,
)
from backend.modules.assets.registry import (
    all_kinds,
    gallery_visible_kinds,
    get_kind,
    model_for,
    resolve_table_to_kind,
)
from backend.modules.assets.types import AssetKind, AssetModule
from backend.modules.assets.workspace_service import (
    Freshness,
    QSearchResolution,
    SortDirection,
    SortField,
    count_project_assets,
    kind_facet_counts,
    list_project_assets,
    resolve_q_search_refs,
    tag_facet_counts,
)

__all__ = [
    "AssetDescriptor",
    "AssetKind",
    "AssetLiveAttachment",
    "AssetModule",
    "AssetTagView",
    "AssetThumbnailHint",
    "Freshness",
    "QSearchResolution",
    "SortDirection",
    "SortField",
    "all_kinds",
    "count_project_assets",
    "gallery_visible_kinds",
    "get_kind",
    "kind_facet_counts",
    "list_project_assets",
    "model_for",
    "resolve_q_search_refs",
    "resolve_table_to_kind",
    "tag_facet_counts",
]
