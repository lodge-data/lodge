"""Search helpers for asset workspace listings."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Iterable, Optional

import sqlalchemy as sa

from backend.modules.assets.types import AssetKind


def _ilike_pattern(q: str) -> str:
    """Escape user input for an ILIKE substring match.

    Backslash-escapes the SQL wildcards so a search like ``"50%"`` matches
    a literal percent rather than a wildcard. The accompanying call must
    pass ``escape="\\\\"``.
    """
    safe = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{safe}%"


def _q_name_match_clause(unioned: sa.Subquery, q_trimmed: str) -> sa.ColumnElement[bool]:
    return unioned.c.name.ilike(_ilike_pattern(q_trimmed), escape="\\")


def _q_filter_clause(
    project_id: uuid.UUID,
    q_trimmed: str,
    kinds: Optional[Iterable[AssetKind | str]],
    q_refs: object,
    unioned: sa.Subquery,
    *,
    include_archived: bool = False,
    kind: AssetKind | None = None,
    entity_candidates: sa.Select | None = None,
) -> sa.ColumnElement[bool]:
    """Return the workspace text-search predicate.

    OpenSearch is a relevance accelerator, not the source of truth for
    membership. Newly-created or newly-registered workspace kinds can lag
    behind the index; SQL name matching keeps exact title searches from
    hiding real project assets while preserving indexed hits when they are
    available.
    """
    name_match = _q_name_match_clause(unioned, q_trimmed)
    # Entity names are synchronously indexed in entity_search_terms. The
    # reviewed definer uses that trigram index and returns only visible IDs;
    # the outer relation still enforces RLS and exact canonical-name matching.
    # Archived entities have no search terms and retain their direct predicate.
    if entity_candidates is None:
        entity_candidates = sa.select(
            sa.func.lodge_entity_search_candidate_ids(project_id, _ilike_pattern(q_trimmed))
        )
    if not include_archived and kind is AssetKind.ENTITY:
        name_match = sa.and_(name_match, unioned.c.id.in_(entity_candidates))
    elif not include_archived and kind is None:
        name_match = sa.and_(
            name_match,
            sa.or_(
                unioned.c.kind != AssetKind.ENTITY.value,
                unioned.c.id.in_(entity_candidates),
            ),
        )
    os_refs = _resolve_q_refs(project_id, q_trimmed, kinds, q_refs)
    if not os_refs:
        return name_match
    return sa.or_(
        name_match,
        sa.tuple_(unioned.c.kind, unioned.c.id).in_([(k, a) for (k, a) in os_refs]),
    )


QSearchRefs = Optional[set[tuple[str, uuid.UUID]]]


@dataclass(frozen=True)
class QSearchResolution:
    refs: QSearchRefs
    degraded: bool = False
    warning: str | None = None


def _opensearch_matching_refs(
    project_id: uuid.UUID,
    q: str,
    *,
    kinds: Optional[Iterable[AssetKind | str]] = None,
) -> QSearchResolution:
    """Return ``(kind, id)`` pairs from the OpenSearch index matching ``q``,
    scoped to ``project_id`` (and optionally narrowed to ``kinds``).

    Returns a resolution wrapper so callers can distinguish disabled search
    from a live OpenSearch failure. Both cases still fall back to the SQL ILIKE
    substring path, but failures are surfaced to the API response instead of
    masquerading as a clean zero-hit search.

    The query asks for the top 500 hits ranked by the existing service's
    BM25 + name-boost + phrase-match strategy. The downstream union
    descriptor query then applies freshness/owner/tag/archived filters
    over that ID set, so SQL stays the source of truth for the rich
    descriptor fields (staleness, tags w/ colors, materialized_at).
    """
    from backend.core.clients.search import get_search_client
    from backend.modules.search.schemas import ASSET_ALIAS
    from backend.modules.search.service import SearchFilters, build_query_body

    client = get_search_client()
    if client is None:
        return QSearchResolution(refs=None)
    kind_values = tuple(
        (k.value if isinstance(k, AssetKind) else AssetKind(k).value) for k in (kinds or ())
    )
    filters = SearchFilters(
        kinds=kind_values,
        project_ids=(str(project_id),),
    )
    body = build_query_body(
        q=q,
        filters=filters,
        # Project scope is already encoded in the filter; ``is_admin``
        # only governs whether the access filter is appended. Treating
        # the call as admin avoids a DB round-trip for accessible_ids
        # — we've already restricted to a single project the caller
        # was authorized against in :func:`_load_project_or_403`.
        is_admin=True,
        accessible_ids=set(),
        size=500,
        from_=0,
    )
    try:
        raw = client.search(index=ASSET_ALIAS, body=body)
    except Exception:  # noqa: BLE001 — fall back to ILIKE on any failure
        return QSearchResolution(
            refs=None,
            degraded=True,
            warning="Search index unavailable; showing exact name matches only.",
        )
    out: set[tuple[str, uuid.UUID]] = set()
    for h in raw.get("hits", {}).get("hits", []):
        src = h.get("_source", {}) or {}
        kind = src.get("kind")
        raw_id = src.get("id") or h.get("_id")
        if not kind or not raw_id:
            continue
        try:
            out.add((str(kind), uuid.UUID(str(raw_id))))
        except (ValueError, TypeError):
            continue
    return QSearchResolution(refs=out)


# Sentinel so callers can pass ``None`` to mean "OpenSearch was tried,
# is unavailable, fall back to ILIKE". A bare ``None`` default would
# conflate that with "no precomputed refs — go ask OpenSearch yourself".
_UNRESOLVED: object = object()


def _resolve_q_refs(
    project_id: uuid.UUID,
    q_trimmed: str,
    kinds: Optional[Iterable[AssetKind | str]],
    precomputed: object,
) -> QSearchRefs:
    """Return the ``q`` ref set, computing it once if not precomputed.

    The endpoint computes once and threads the result through
    ``list_project_assets`` / ``count_project_assets`` /
    ``tag_facet_counts`` so we only round-trip OpenSearch a single
    time per workspace fetch instead of three.
    """
    if isinstance(precomputed, QSearchResolution):
        return precomputed.refs
    if precomputed is _UNRESOLVED:
        return _opensearch_matching_refs(project_id, q_trimmed, kinds=kinds).refs
    return precomputed  # type: ignore[return-value]


def resolve_q_search_refs(
    project_id: uuid.UUID,
    q: Optional[str],
    *,
    kinds: Optional[Iterable[AssetKind | str]] = None,
) -> QSearchResolution:
    """Public helper for callers (the workspace endpoint) that want to
    resolve the OpenSearch hit set once and reuse it across the trio
    of list/count/tag_facet queries."""
    q_trimmed = q.strip() if q else None
    if not q_trimmed:
        return QSearchResolution(refs=None)
    return _opensearch_matching_refs(project_id, q_trimmed, kinds=kinds)
