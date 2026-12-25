"""Live governed asset search and the workspace index query builder."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any, Optional

from sqlmodel import Session

from backend.core.project_branches.namespace import visible_project_branch_namespaces
from backend.modules.search.access import accessible_project_ids

_FACET_FIELDS: tuple[tuple[str, str], ...] = (
    # (response key, indexed field). The response key mirrors the
    # field name today, but keeping the pair explicit lets 9.5's
    # endpoint rename the UI key without touching mapping.
    ("kind", "kind"),
    ("project_id", "project_id"),
    ("owner_id", "owner_id"),
    ("tags", "tags"),
    ("glossary_terms", "glossary_terms"),
    ("quality_status", "quality_status"),
)


@dataclass(frozen=True)
class SearchHit:
    id: str
    kind: str
    name: str
    description: str
    project_id: Optional[str]
    owner_id: Optional[str]
    tags: tuple[str, ...] = ()
    glossary_terms: tuple[str, ...] = ()
    quality_status: str = "no_rules"
    archived_at: Optional[str] = None
    score: float = 0.0


@dataclass(frozen=True)
class SearchResult:
    total: int
    hits: tuple[SearchHit, ...]
    facets: dict[str, list[tuple[str, int]]] = field(default_factory=dict)


@dataclass(frozen=True)
class SearchFilters:
    kinds: tuple[str, ...] = ()
    project_ids: tuple[str, ...] = ()
    owner_ids: tuple[str, ...] = ()
    tags: tuple[str, ...] = ()
    glossary_terms: tuple[str, ...] = ()
    quality_statuses: tuple[str, ...] = ()
    include_archived: bool = False


def _text_query(q: str) -> dict[str, Any]:
    """Full-text match: name is boosted over description, and an
    exact phrase on ``name.raw`` promotes exact hits to the top.
    Empty ``q`` degrades to a match-all so facet-only browsing
    works."""
    q = (q or "").strip()
    if not q:
        return {"match_all": {}}
    return {
        "bool": {
            "should": [
                {"multi_match": {"query": q, "fields": ["name^3", "description"]}},
                {"match_phrase": {"name.raw": {"query": q, "boost": 5.0}}},
            ],
            "minimum_should_match": 1,
        }
    }


def _access_filter(
    is_admin: bool,
    accessible_ids: set[uuid.UUID],
) -> Optional[dict[str, Any]]:
    """Return the permission filter clause, or ``None`` for admins.

    Non-admin with zero accessible projects returns a contradictory
    filter (``terms`` with an empty list) — OpenSearch matches
    nothing, which is the correct answer. We never fall back to
    "no filter" for an empty accessible set; that would leak every
    doc in the cluster to a user with no memberships.
    """
    if is_admin:
        return None
    return {"terms": {"project_id": [str(pid) for pid in sorted(accessible_ids)]}}


def _facet_filter_clauses(filters: SearchFilters) -> list[dict[str, Any]]:
    clauses: list[dict[str, Any]] = []
    if not filters.include_archived:
        clauses.append({"bool": {"must_not": [{"exists": {"field": "archived_at"}}]}})
    if filters.kinds:
        clauses.append({"terms": {"kind": list(filters.kinds)}})
    if filters.project_ids:
        clauses.append({"terms": {"project_id": list(filters.project_ids)}})
    if filters.owner_ids:
        clauses.append({"terms": {"owner_id": list(filters.owner_ids)}})
    if filters.tags:
        # AND semantics across multiple tags — matches the tag
        # facet sidebar convention.
        for tag in filters.tags:
            clauses.append({"term": {"tags": tag}})
    if filters.glossary_terms:
        for term in filters.glossary_terms:
            clauses.append({"term": {"glossary_terms": term}})
    if filters.quality_statuses:
        clauses.append({"terms": {"quality_status": list(filters.quality_statuses)}})
    return clauses


def build_query_body(
    *,
    q: str,
    filters: SearchFilters,
    is_admin: bool,
    accessible_ids: set[uuid.UUID],
    size: int,
    from_: int,
    tenant_id: Optional[uuid.UUID] = None,
    excluded_asset_ids_by_kind: Optional[dict[str, set[uuid.UUID]]] = None,
) -> dict[str, Any]:
    """Compose the OpenSearch request body. Exported for test
    visibility + admin debug tooling.

    When ``tenant_id`` is provided, an explicit
    ``terms.tenant_id`` filter is added at the OpenSearch layer.
    The Postgres-side ``accessible_project_ids`` filter ALSO scopes
    by tenant, but a future bug in that helper, a project_id
    collision, or a tenant_id corruption on an indexed doc would
    silently leak cross-tenant results. The OpenSearch-level
    filter is mechanical defense-in-depth: a tenant-A query
    cannot return a tenant-B doc even if every other check fails.

    ``tenant_id=None`` is the legacy single-tenant / unscoped-
    admin path — no tenant filter is added so cross-tenant
    sysadmin tooling continues to work.
    """
    filter_clauses = _facet_filter_clauses(filters)
    access = _access_filter(is_admin, accessible_ids)
    if access is not None:
        filter_clauses.append(access)
    if tenant_id is not None:
        # OpenSearch-layer tenant scope. ``terms`` (not ``term``)
        # so the array can grow if a future federated-search PR
        # needs cross-tenant queries — adding more values here is
        # the explicit way to widen scope, never by removing the
        # filter.
        #
        # The ``must_not exists`` arm is a multitenancy transition
        # workaround: legacy indexed docs carry ``tenant_id: null``
        # (the underlying asset row is null-tenant), and a strict
        # ``terms`` filter would exclude every legacy doc, leaving
        # an admin with zero search hits even on a fully-indexed
        # deployment. The null arm becomes a no-op once every asset
        # carries a real tenant_id and the next reindex repopulates
        # the OpenSearch tenant_id field.
        filter_clauses.append(
            {
                "bool": {
                    "should": [
                        {"terms": {"tenant_id": [str(tenant_id)]}},
                        {"bool": {"must_not": {"exists": {"field": "tenant_id"}}}},
                    ],
                    "minimum_should_match": 1,
                }
            }
        )
    filter_clauses.append(
        {
            "terms": {
                "branch_namespace": list(visible_project_branch_namespaces()),
            }
        }
    )

    must_not = [
        {
            "bool": {
                "filter": [
                    {"term": {"kind": kind}},
                    {"terms": {"id": [str(asset_id) for asset_id in sorted(asset_ids)]}},
                ]
            }
        }
        for kind, asset_ids in sorted((excluded_asset_ids_by_kind or {}).items())
        if asset_ids
    ]

    body: dict[str, Any] = {
        "query": {
            "bool": {
                "must": [_text_query(q)],
                "filter": filter_clauses,
                "must_not": must_not,
            }
        },
        "size": size,
        "from": from_,
        "_source": [
            "id",
            "branch_namespace",
            "kind",
            "name",
            "description",
            "project_id",
            "owner_id",
            "tags",
            "glossary_terms",
            "quality_status",
            "archived_at",
        ],
        "aggs": {
            key: {"terms": {"field": field_name, "size": 50}} for key, field_name in _FACET_FIELDS
        },
    }
    return body


def query(
    session: Session,
    *,
    q: str,
    user_id: uuid.UUID,
    is_admin: bool = False,
    filters: Optional[SearchFilters] = None,
    size: int = 25,
    from_: int = 0,
    tenant_id: Optional[uuid.UUID] = None,
    granted_project_ids: Optional[list[uuid.UUID]] = None,
    excluded_asset_ids_by_kind: Optional[dict[str, set[uuid.UUID]]] = None,
) -> SearchResult:
    """Search live governed rows with complete pages, totals and facets.

    External indexes can accelerate workspace candidates; they cannot be
    authoritative for personal ownership, current asset access or counts.
    """
    filters = filters or SearchFilters()
    accessible: set[uuid.UUID] = (
        set() if is_admin else accessible_project_ids(session, user_id, tenant_id=tenant_id)
    )
    # A project-scoped API key narrows the result set even for an admin,
    # whose branch above deliberately skips the project filter. Without
    # this, full-text search returns hits from every project the *user*
    # can see rather than the ones the key was issued for.
    if granted_project_ids is not None:
        allowlist = set(granted_project_ids)
        accessible = allowlist if is_admin else accessible & allowlist
        if not accessible:
            return SearchResult(total=0, hits=(), facets={k: [] for k, _ in _FACET_FIELDS})
        is_admin = False
    # An empty project scope must never become an unrestricted query.
    if not is_admin and not accessible:
        return SearchResult(total=0, hits=(), facets={k: [] for k, _ in _FACET_FIELDS})

    from backend.modules.search.sql_search import query_sql

    return query_sql(
        session,
        q=q,
        user_id=user_id,
        filters=filters,
        accessible_ids=None if is_admin else accessible,
        tenant_id=tenant_id,
        size=size,
        from_=from_,
        excluded_asset_ids_by_kind=excluded_asset_ids_by_kind,
    )


__all__ = [
    "SearchFilters",
    "SearchHit",
    "SearchResult",
    "build_query_body",
    "query",
]
