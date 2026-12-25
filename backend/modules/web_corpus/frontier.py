"""Quality-aware SQL frontier scheduling for web corpus crawls."""

from __future__ import annotations

from typing import Any, cast

from sqlalchemy import and_
from sqlalchemy import select as sa_select
from sqlmodel import Session, col, select

from backend.models.base import utcnow
from backend.models.web_corpus import WebCorpus, WebCrawlHostPolicy, WebCrawlUrl
from backend.modules.web_corpus.config import CrawlConfig
from backend.modules.web_corpus.frontier_classification import (
    page_class_for_url,
    source_family_for_host,
)
from backend.modules.web_corpus.frontier_feedback import apply_frontier_feedback
from backend.modules.web_corpus.robots import RobotsPolicy


def next_frontier_batch(
    *,
    session: Session,
    corpus: WebCorpus,
    config: CrawlConfig,
    robots: RobotsPolicy,
    limit: int,
) -> list[WebCrawlUrl]:
    """Return the next ready URL batch with per-host diversity.

    Frontera-style production frontiers do not simply pop global FIFO rows; they
    request batches with host caps so one prolific site cannot starve the rest
    of discovery. This implements that pattern directly in SQL with a host
    window rank, while keeping robots readiness as the final gate.
    """

    while True:
        now = utcnow()
        table = cast(Any, WebCrawlUrl).__table__
        host_policy_table = cast(Any, WebCrawlHostPolicy).__table__
        base = (
            sa_select(
                table.c.id,
                table.c.frontier_score,
                table.c.priority,
                table.c.first_discovered_at,
                table.c.host,
            )
            .select_from(
                table.outerjoin(
                    host_policy_table,
                    and_(
                        host_policy_table.c.corpus_id == table.c.corpus_id,
                        host_policy_table.c.host == table.c.host,
                    ),
                )
            )
            .where(table.c.corpus_id == corpus.id)
            .where(table.c.status == "queued")
            .where(table.c.frontier_score >= config.min_frontier_score)
            .where((table.c.next_fetch_after.is_(None)) | (table.c.next_fetch_after <= now))
            .where(
                (host_policy_table.c.next_fetch_after.is_(None))
                | (host_policy_table.c.next_fetch_after <= now)
            )
        )
        if config.max_depth is not None:
            base = base.where(table.c.depth <= config.max_depth)

        ranked = base.add_columns(
            _host_rank().label("host_rank"),
        ).subquery()
        id_statement = (
            sa_select(ranked.c.id)
            .where(ranked.c.host_rank <= config.frontier_max_requests_per_host_batch)
            .order_by(
                ranked.c.frontier_score.desc(),
                ranked.c.priority.desc(),
                ranked.c.first_discovered_at.asc(),
            )
            .limit(config.frontier_candidate_batch_size)
        )
        candidate_ids = list(session.scalars(id_statement).all())
        if not candidate_ids:
            return []

        statement = (
            select(WebCrawlUrl)
            .where(col(WebCrawlUrl.id).in_(candidate_ids))
            .order_by(
                col(WebCrawlUrl.frontier_score).desc(),
                col(WebCrawlUrl.priority).desc(),
                col(WebCrawlUrl.first_discovered_at).asc(),
            )
            .with_for_update(skip_locked=True)
        )
        frontier_batch = list(session.scalars(statement).all())
        if not frontier_batch:
            return []
        budgeted_batch = _apply_batch_budgets(
            _apply_live_feedback(frontier_batch, config),
            config,
        )
        ready: list[WebCrawlUrl] = []
        for frontier in budgeted_batch:
            if robots.host_ready(corpus=corpus, frontier=frontier, now=now):
                ready.append(frontier)
                if len(ready) >= limit:
                    return ready
        session.flush()
        if ready:
            return ready


def _host_rank():
    from sqlalchemy import func

    table = cast(Any, WebCrawlUrl).__table__
    return func.row_number().over(
        partition_by=table.c.host,
        order_by=(
            table.c.frontier_score.desc(),
            table.c.priority.desc(),
            table.c.first_discovered_at.asc(),
        ),
    )


def _apply_batch_budgets(
    frontier_batch: list[WebCrawlUrl],
    config: CrawlConfig,
) -> list[WebCrawlUrl]:
    if not frontier_batch:
        return []
    source_family_counts: dict[str, int] = {}
    page_class_counts: dict[str, int] = {}
    selected: list[WebCrawlUrl] = []
    for frontier in frontier_batch:
        source_family = _frontier_source_family(frontier)
        if (
            source_family_counts.get(source_family, 0)
            >= config.frontier_max_requests_per_source_family_batch
        ):
            continue
        page_class = _frontier_page_class(frontier)
        page_class_limit = config.frontier_page_class_batch_limits.get(page_class)
        if (
            page_class_limit is not None
            and page_class_counts.get(page_class, 0) >= page_class_limit
        ):
            continue
        selected.append(frontier)
        source_family_counts[source_family] = source_family_counts.get(source_family, 0) + 1
        page_class_counts[page_class] = page_class_counts.get(page_class, 0) + 1
    return selected or frontier_batch[:1]


def _apply_live_feedback(
    frontier_batch: list[WebCrawlUrl],
    config: CrawlConfig,
) -> list[WebCrawlUrl]:
    if config.frontier_feedback is None:
        return frontier_batch

    selected: list[WebCrawlUrl] = []
    for frontier in frontier_batch:
        source_family = _frontier_source_family(frontier)
        page_class = _frontier_page_class(frontier)
        original_score = _frontier_feedback_original_score(frontier)
        adjusted_score, feedback_signals = apply_frontier_feedback(
            score=original_score,
            source_family=source_family,
            page_class=page_class,
            feedback=config.frontier_feedback,
        )
        if feedback_signals:
            _persist_live_feedback(
                frontier=frontier,
                adjusted_score=adjusted_score,
                feedback_signals=feedback_signals,
                source_family=source_family,
                page_class=page_class,
            )
        if adjusted_score >= config.min_frontier_score:
            selected.append(frontier)
    return selected


def _frontier_feedback_original_score(frontier: WebCrawlUrl) -> float:
    metadata = frontier.metadata_json or {}
    frontier_metadata = metadata.get("frontier") if isinstance(metadata, dict) else None
    signals = frontier_metadata.get("signals") if isinstance(frontier_metadata, dict) else None
    if isinstance(signals, dict):
        original_score = signals.get("feedback_original_score")
        if isinstance(original_score, int | float):
            return float(original_score)
    return float(frontier.frontier_score)


def _persist_live_feedback(
    *,
    frontier: WebCrawlUrl,
    adjusted_score: float,
    feedback_signals: dict[str, Any],
    source_family: str,
    page_class: str,
) -> None:
    metadata = frontier.metadata_json or {}
    frontier_metadata = metadata.get("frontier") if isinstance(metadata, dict) else None
    if not isinstance(frontier_metadata, dict):
        frontier_metadata = {}
    signals = frontier_metadata.get("signals")
    if not isinstance(signals, dict):
        signals = {}
    reasons = frontier_metadata.get("reasons")
    if not isinstance(reasons, list):
        reasons = []
    if "frontier_feedback" not in reasons:
        reasons = [*reasons, "frontier_feedback"]
    frontier.frontier_score = adjusted_score
    frontier.metadata_json = {
        **metadata,
        "frontier": {
            **frontier_metadata,
            "score": adjusted_score,
            "signals": {**signals, **feedback_signals},
            "reasons": reasons,
            "source_family": source_family,
            "page_class": page_class,
            "live_feedback": True,
        },
    }


def _frontier_source_family(frontier: WebCrawlUrl) -> str:
    metadata = frontier.metadata_json or {}
    frontier_metadata = metadata.get("frontier") if isinstance(metadata, dict) else None
    if isinstance(frontier_metadata, dict):
        source_family = frontier_metadata.get("source_family")
        if isinstance(source_family, str) and source_family:
            return source_family
    return source_family_for_host(frontier.host)


def _frontier_page_class(frontier: WebCrawlUrl) -> str:
    metadata = frontier.metadata_json or {}
    frontier_metadata = metadata.get("frontier") if isinstance(metadata, dict) else None
    if isinstance(frontier_metadata, dict):
        page_class = frontier_metadata.get("page_class")
        if isinstance(page_class, str) and page_class:
            return page_class
    return page_class_for_url(frontier.canonical_url)


__all__ = ["next_frontier_batch"]
