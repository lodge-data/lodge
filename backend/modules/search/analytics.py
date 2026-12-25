"""Search analytics — query log + aggregations.

``log_query`` writes one row per search request. The endpoint
calls it after assembling the response so the latency + result
count are known; errors are swallowed so the primary search
surface never fails because the log did. ``top_queries`` and
``zero_result_queries`` back the admin dashboard.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import func
from sqlmodel import Session, col, select

from backend.models.search.clicks import SearchClickEvent
from backend.models.search.queries import SearchQuery

logger = logging.getLogger(__name__)

# Truncate stored ``q`` at the column width — a pathological large
# query body can't blow up the row. The endpoint also caps input
# via FastAPI's route param, this is defence-in-depth.
_Q_MAX = 512

# Cap on ``clicked_rank`` so a hostile client can't skew analytics
# by reporting rank=MAX_INT. Real result lists are bounded at the
# endpoint layer (200 hits max) — 10_000 is a generous ceiling.
_RANK_MAX = 10_000


def log_query(
    session: Session,
    *,
    user_id: uuid.UUID,
    q: str,
    filter_count: int,
    results_count: int,
    latency_ms: Optional[int] = None,
    tenant_id: Optional[uuid.UUID] = None,
) -> None:
    """Record one search. Swallows exceptions — analytics writes
    must never mask the primary request's success/failure from
    the caller. Caller is responsible for session commit
    semantics (the endpoint owns the request tx)."""
    try:
        row = SearchQuery(
            user_id=user_id,
            tenant_id=tenant_id,
            q=(q or "")[:_Q_MAX],
            filter_count=max(0, filter_count),
            results_count=max(0, results_count),
            latency_ms=latency_ms,
        )
        session.add(row)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Failed to log search query: %s", exc)


def log_click(
    session: Session,
    *,
    user_id: uuid.UUID,
    q: str,
    clicked_kind: str,
    clicked_id: uuid.UUID,
    clicked_rank: int = 1,
    tenant_id: Optional[uuid.UUID] = None,
) -> None:
    """Record one result click. Swallows exceptions like
    :func:`log_query` — click analytics must never mask the
    primary UI's success. Caller owns the session commit.

    ``q`` is truncated to match :class:`SearchQuery`'s 512 cap
    so the ``(user_id, q)`` join key is byte-identical across
    the two tables. ``clicked_rank`` is clamped to
    ``[1, _RANK_MAX]`` so a hostile client can't skew CTR with
    rank=MAX_INT.
    """
    try:
        row = SearchClickEvent(
            user_id=user_id,
            tenant_id=tenant_id,
            q=(q or "")[:_Q_MAX],
            clicked_kind=clicked_kind,
            clicked_id=clicked_id,
            clicked_rank=max(1, min(_RANK_MAX, clicked_rank)),
        )
        session.add(row)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Failed to log search click: %s", exc)


@dataclass(frozen=True)
class QueryStat:
    q: str
    count: int


@dataclass(frozen=True)
class SearchAnalyticsSummary:
    total_queries: int
    zero_result_queries: int
    unique_users: int
    top_queries: tuple[QueryStat, ...]
    top_zero_result_queries: tuple[QueryStat, ...]
    total_clicks: int = 0
    # Click-through rate = total_clicks / non-zero-result queries.
    # Expressed as a float in ``[0, ...]``; in practice near 0-1
    # but not capped at 1 because one query can generate multiple
    # clicks. Admin UIs format as a percentage. None when there
    # are no qualifying queries (avoids a divide-by-zero token in
    # the response).
    click_through_rate: Optional[float] = None
    top_clicked_queries: tuple[QueryStat, ...] = ()


def summarize(
    session: Session,
    *,
    since: Optional[datetime] = None,
    tenant_id: Optional[uuid.UUID] = None,
    top_n: int = 20,
) -> SearchAnalyticsSummary:
    """Roll up query log for the admin dashboard.

    ``since`` defaults to 30 days ago. ``tenant_id`` scopes the
    rollup; NULL matches the legacy single-tenant deployment that
    predates tenant scoping.
    Only non-empty queries are counted in the ``top_queries`` and
    ``top_zero_result_queries`` aggregations — empty ``q`` is the
    browse-by-facet-only case and would dominate the top list
    otherwise, drowning out the signal.
    """
    since = since or datetime.now(timezone.utc) - timedelta(days=30)
    tenant_pred = (
        col(SearchQuery.tenant_id).is_(None)
        if tenant_id is None
        else col(SearchQuery.tenant_id) == tenant_id
    )

    total = int(
        session.execute(
            select(func.count())
            .select_from(SearchQuery)
            .where(col(SearchQuery.emitted_at) >= since)
            .where(tenant_pred)
        ).scalar_one()
    )
    zero = int(
        session.execute(
            select(func.count())
            .select_from(SearchQuery)
            .where(col(SearchQuery.emitted_at) >= since)
            .where(col(SearchQuery.results_count) == 0)
            .where(tenant_pred)
        ).scalar_one()
    )
    users = int(
        session.execute(
            select(func.count(func.distinct(SearchQuery.user_id)))
            .where(col(SearchQuery.emitted_at) >= since)
            .where(tenant_pred)
        ).scalar_one()
    )
    # ORDER BY on func.count() directly; labelling the column and
    # then ordering by col("label") doesn't resolve in SQLAlchemy
    # 2.x the way it used to — pass the expression through.
    count_expr = func.count()
    top_stmt = (
        select(SearchQuery.q, count_expr)
        .where(col(SearchQuery.emitted_at) >= since)
        .where(col(SearchQuery.q) != "")
        .where(tenant_pred)
        .group_by(SearchQuery.q)
        .order_by(count_expr.desc(), col(SearchQuery.q).asc())
        .limit(top_n)
    )
    top = tuple(QueryStat(q=q, count=int(c)) for q, c in session.execute(top_stmt).all())
    zero_stmt = (
        select(SearchQuery.q, count_expr)
        .where(col(SearchQuery.emitted_at) >= since)
        .where(col(SearchQuery.q) != "")
        .where(col(SearchQuery.results_count) == 0)
        .where(tenant_pred)
        .group_by(SearchQuery.q)
        .order_by(count_expr.desc(), col(SearchQuery.q).asc())
        .limit(top_n)
    )
    top_zero = tuple(QueryStat(q=q, count=int(c)) for q, c in session.execute(zero_stmt).all())

    # Click-through rollup. Scoped with the same tenant pred +
    # since window as queries so rate is computed over a
    # consistent horizon. Tenant mismatches (a click row for a
    # tenant no longer resolved in the query window) naturally
    # fall out of both numerator + denominator.
    click_tenant_pred = (
        col(SearchClickEvent.tenant_id).is_(None)
        if tenant_id is None
        else col(SearchClickEvent.tenant_id) == tenant_id
    )
    total_clicks = int(
        session.execute(
            select(func.count())
            .select_from(SearchClickEvent)
            .where(col(SearchClickEvent.emitted_at) >= since)
            .where(click_tenant_pred)
        ).scalar_one()
    )
    # CTR: clicks / queries-with-results. Denominator is queries
    # that COULD have had a click (non-zero results) so a feed
    # full of zero-result queries doesn't drag the rate down
    # artificially. None when denominator is 0.
    non_zero_queries = total - zero
    ctr: Optional[float] = None
    if non_zero_queries > 0:
        ctr = float(total_clicks) / float(non_zero_queries)
    top_clicked_stmt = (
        select(SearchClickEvent.q, count_expr)
        .where(col(SearchClickEvent.emitted_at) >= since)
        .where(col(SearchClickEvent.q) != "")
        .where(click_tenant_pred)
        .group_by(SearchClickEvent.q)
        .order_by(count_expr.desc(), col(SearchClickEvent.q).asc())
        .limit(top_n)
    )
    top_clicked = tuple(
        QueryStat(q=q, count=int(c)) for q, c in session.execute(top_clicked_stmt).all()
    )
    return SearchAnalyticsSummary(
        total_queries=total,
        zero_result_queries=zero,
        unique_users=users,
        top_queries=top,
        top_zero_result_queries=top_zero,
        total_clicks=total_clicks,
        click_through_rate=ctr,
        top_clicked_queries=top_clicked,
    )


__all__ = [
    "QueryStat",
    "SearchAnalyticsSummary",
    "log_click",
    "log_query",
    "summarize",
]
