"""Global asset search endpoint — cross-asset, permission-aware.

Wraps :func:`backend.modules.search.query` in an HTTP surface. The
service already handles permission scoping, facet aggregation,
and complete pagination — this layer only translates query
parameters to the typed :class:`SearchFilters` shape and flattens
the :class:`SearchResult` into a JSON-friendly response.

Distinct from the legacy ``/search/query`` RAG endpoint in
``backend/api/search/__init__.py``, which runs embedding-based retrieval
over document chunks. This endpoint is the cmd-K palette backend
and the cross-asset catalog search.
"""

from __future__ import annotations

import logging
import time
import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel

from backend.api.auth import get_current_user
from backend.api.deps import get_session, parse_actor
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id
from backend.models.access.users import User
from backend.modules.assets import AssetKind
from backend.modules.search import SearchFilters
from backend.modules.search import query as run_search
from backend.modules.search.analytics import log_query

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/search/assets", tags=["search"])


class AssetSearchHit(BaseModel):
    id: str
    kind: str
    name: str
    description: str
    project_id: Optional[str]
    owner_id: Optional[str]
    tags: list[str]
    glossary_terms: list[str]
    quality_status: str = "no_rules"
    archived_at: Optional[str] = None
    score: float


class AssetSearchFacetBucket(BaseModel):
    key: str
    count: int


class AssetSearchResponse(BaseModel):
    total: int
    hits: list[AssetSearchHit]
    facets: dict[str, list[AssetSearchFacetBucket]]


def _parse_uuid(value: str) -> Optional[uuid.UUID]:
    """Coerce a string to UUID, returning None on parse failure.

    Used on the comma-safe query-param filter lists — a bad UUID
    shouldn't 500 the whole request; it just drops that one
    filter value and continues (the remaining legit ids still
    constrain the result set).
    """
    try:
        return uuid.UUID(value)
    except (ValueError, TypeError, AttributeError):
        return None


def _coerce_uuids(values: Optional[list[str]]) -> tuple[str, ...]:
    if not values:
        return ()
    return tuple(str(u) for u in (_parse_uuid(v) for v in values) if u is not None)


@router.get("", response_model=AssetSearchResponse)
def search_assets(
    q: str = Query(default=""),
    kind: Optional[list[AssetKind]] = Query(default=None),
    project_id: Optional[list[str]] = Query(default=None),
    owner_id: Optional[list[str]] = Query(default=None),
    tag: Optional[list[str]] = Query(default=None),
    glossary_term: Optional[list[str]] = Query(default=None),
    quality_status: Optional[list[str]] = Query(default=None),
    include_archived: bool = Query(default=False),
    size: int = Query(default=25, ge=1, le=200),
    from_: int = Query(default=0, ge=0, alias="from"),
    user: AuthUser = Depends(get_current_user),
) -> AssetSearchResponse:
    """Full-text search with permission-aware filtering + facets.

    Empty ``q`` with a set of facet filters is a valid browse
    query — the service degrades to ``match_all`` under the
    hood. An authenticated user with zero accessible projects
    receives an empty result set (the service's short-circuit
    path), never leaks cross-project hits.

    The ``is_admin`` flag is re-validated against the DB for
    every request rather than trusted from the JWT claim. This
    endpoint is the first place where admin privileges have a
    data-exfiltration consequence (admin skips the project_id
    filter entirely), so a user demoted mid-session must NOT be
    able to keep searching cross-project for their token's
    remaining TTL.
    """
    filters = SearchFilters(
        kinds=tuple(k.value for k in (kind or ())),
        project_ids=_coerce_uuids(project_id),
        owner_ids=_coerce_uuids(owner_id),
        tags=tuple(tag or ()),
        glossary_terms=tuple(glossary_term or ()),
        quality_statuses=tuple(quality_status or ()),
        include_archived=include_archived,
    )
    caller_uuid = parse_actor(user)

    with get_session() as session:
        # DB-authoritative admin check — don't trust the JWT claim.
        db_user = session.get(User, caller_uuid)
        # Authentication must still identify a current active person, even
        # when a token was issued before deprovisioning.
        if db_user is None or not db_user.is_active:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="User not found or deactivated",
            )
        is_admin = bool(db_user.is_admin)
        t_start = time.perf_counter()
        # Authentication has already validated and stamped the selected
        # tenant, including an authorized admin X-Tenant-Id override.
        caller_tenant_id = get_tenant_id()
        result = run_search(
            session,
            q=q,
            user_id=caller_uuid,
            is_admin=is_admin,
            filters=filters,
            size=size,
            from_=from_,
            tenant_id=caller_tenant_id,
            # Threaded explicitly: the service takes a bare user id, so
            # the allowlist on the AuthUser would otherwise be dropped
            # here and search would span every project the user can see.
            granted_project_ids=user.granted_project_ids,
        )
        latency_ms = int((time.perf_counter() - t_start) * 1000)
        # Fire-and-forget log row — must never raise out to the
        # caller, not even at commit time. DB-level constraint
        # violations (e.g. FK miss if the user row was deleted
        # between parse_actor and now) don't surface until commit,
        # so the guard wraps the commit itself. On failure we
        # rollback — the endpoint is otherwise read-only so
        # nothing else is in flight.
        log_query(
            session,
            user_id=caller_uuid,
            q=q,
            filter_count=sum(
                len(v)
                for v in (
                    filters.kinds,
                    filters.project_ids,
                    filters.owner_ids,
                    filters.tags,
                    filters.glossary_terms,
                    filters.quality_statuses,
                    (("include_archived",) if filters.include_archived else ()),
                )
            ),
            results_count=result.total,
            latency_ms=latency_ms,
            tenant_id=caller_tenant_id,
        )
        try:
            session.commit()
        except Exception:
            logger.warning(
                "search_analytics: commit failed; search result still returned",
                exc_info=True,
            )
            session.rollback()

    return AssetSearchResponse(
        total=result.total,
        hits=[
            AssetSearchHit(
                id=h.id,
                kind=h.kind,
                name=h.name,
                description=h.description,
                project_id=h.project_id,
                owner_id=h.owner_id,
                tags=list(h.tags),
                glossary_terms=list(h.glossary_terms),
                quality_status=h.quality_status,
                archived_at=h.archived_at,
                score=h.score,
            )
            for h in result.hits
        ],
        facets={
            facet: [AssetSearchFacetBucket(key=k, count=c) for k, c in buckets]
            for facet, buckets in result.facets.items()
        },
    )
