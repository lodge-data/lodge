"""OpenSearch index schemas.

One index per :class:`AssetKind`, unioned under a single alias so
cross-asset queries (the cmd-K palette + ``GET /api/search``) hit a
single target without the caller caring about kind-specific indexes.

Mapping decisions:

- ``id``, ``tenant_id``, ``project_id``, ``owner_id``, ``kind``,
  ``tags``, ``glossary_terms``, ``quality_status`` are ``keyword`` — we filter / facet
  on them exactly, never full-text match.
- ``name`` is ``text`` with a ``keyword`` sub-field (``.raw``) so
  the palette can full-text match while the facet sidebar can
  aggregate exact values.
- ``description`` is ``text`` only — never aggregated.
- ``updated_at`` and ``archived_at`` are ``date`` (ISO-8601 strict so
  the indexer can't silently land malformed timestamps).
- ``dynamic: strict`` blocks indexer bugs that try to stash
  unexpected fields; schema evolution is deliberate.

The mapping does NOT include permission data — the query service
enforces access by filtering on ``tenant_id`` (mechanical
defense-in-depth at the OpenSearch layer) + ``project_id``
(the per-user accessible-projects set computed in Postgres). Keeping
ACL evaluation in Postgres means permission changes don't require a
reindex.
"""

from __future__ import annotations

from typing import Any

from backend.modules.assets import AssetKind

# Alias name every reader points at. Writers always target a
# concrete index (``index_name_for(kind)``); the alias rolls up the
# full set for UNION reads.
ASSET_ALIAS = "lodge_assets"

# Single-node sizing. Operators scaling out can tune these via
# ``PUT /<index>/_settings`` without touching code.
INDEX_SETTINGS: dict[str, Any] = {
    "number_of_shards": 1,
    "number_of_replicas": 0,
    "refresh_interval": "1s",
}


def index_name_for(kind: AssetKind) -> str:
    """Physical index name for one asset kind.

    Prefixed with ``lodge_asset_`` to namespace against co-tenant
    indexes a single-cluster operator might add later.
    """
    return f"lodge_asset_{kind.value}"


def build_asset_mapping(kind: AssetKind) -> dict[str, Any]:
    """Full index body (settings + mappings) for one asset kind.

    ``kind`` is accepted for future flexibility (e.g., kind-specific
    analyzers or dedicated nested fields) — all kinds currently
    share the same mapping, so the parameter is a hook, not a
    varying input.
    """
    return {
        "settings": INDEX_SETTINGS,
        "mappings": {
            "dynamic": "strict",
            "properties": {
                "id": {"type": "keyword"},
                "branch_namespace": {"type": "keyword"},
                "tenant_id": {"type": "keyword"},
                "project_id": {"type": "keyword"},
                "owner_id": {"type": "keyword"},
                "kind": {"type": "keyword"},
                "tags": {"type": "keyword"},
                "glossary_terms": {"type": "keyword"},
                "quality_status": {"type": "keyword"},
                "name": {
                    "type": "text",
                    "fields": {
                        "raw": {"type": "keyword"},
                    },
                },
                "description": {"type": "text"},
                # Full text body — populated by the document workspace
                # indexer with materialized_text, and by future
                # publication / document indexers as they extend the
                # build_document path. Other kinds emit no body_text and
                # the field stays unpopulated, which is fine for an
                # OpenSearch ``text`` field.
                "body_text": {"type": "text"},
                "updated_at": {
                    "type": "date",
                    "format": "strict_date_optional_time||epoch_millis",
                },
                "archived_at": {
                    "type": "date",
                    "format": "strict_date_optional_time||epoch_millis",
                },
            },
        },
    }


__all__ = [
    "ASSET_ALIAS",
    "INDEX_SETTINGS",
    "build_asset_mapping",
    "index_name_for",
]
