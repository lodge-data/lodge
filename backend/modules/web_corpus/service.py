"""Persistence helpers for private web corpus assets and frontier rows."""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any, Iterable, Mapping

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from backend.models.base import utcnow
from backend.models.projects.projects import Project, get_project_tenant_id
from backend.models.web_corpus import WebCorpus, WebCorpusSeed, WebCrawlUrl
from backend.modules.web_corpus.frontier_classification import frontier_budget_metadata
from backend.modules.web_corpus.frontier_feedback import (
    FrontierFeedback,
    apply_frontier_feedback,
)
from backend.modules.web_corpus.quality import score_seed_url, score_url_candidate
from backend.modules.web_corpus.seed_lineage import (
    SeedUrlInput,
    merge_lineage_into_metadata,
    merge_seed_metadata,
    normalize_seed_input,
    normalize_seed_metadata,
    seed_lineage_payload,
)
from backend.modules.web_corpus.url import UrlRejected, canonicalize_url


class WebCorpusError(ValueError):
    """Base error for invalid corpus operations."""


class DuplicateCorpusNameError(WebCorpusError):
    """Raised when a corpus name already exists in a project scope."""


def create_corpus(
    session: Session,
    *,
    project_id: uuid.UUID,
    name: str,
    description: str | None = None,
    default_crawl_config: dict[str, Any] | None = None,
) -> WebCorpus:
    """Create a project-scoped web corpus asset."""

    project = session.get(Project, project_id)
    if project is None:
        raise WebCorpusError(f"project {project_id} does not exist")
    normalized_name = " ".join(name.split())
    if not normalized_name:
        raise WebCorpusError("corpus name must not be blank")

    corpus = WebCorpus(
        tenant_id=project.tenant_id,
        project_id=project_id,
        name=normalized_name,
        description=description,
        default_crawl_config=dict(default_crawl_config or {}),
    )
    session.add(corpus)
    try:
        session.flush()
    except IntegrityError as exc:
        session.rollback()
        raise DuplicateCorpusNameError(
            f"web corpus {normalized_name!r} already exists in project {project_id}"
        ) from exc
    return corpus


def enqueue_seed_urls(
    session: Session,
    *,
    corpus: WebCorpus,
    seed_urls: Iterable[str | Mapping[str, Any] | SeedUrlInput],
    seed_kind: str = "url",
    seed_metadata: Mapping[str, Any] | None = None,
) -> tuple[int, int]:
    """Persist seeds and enqueue new frontier URLs.

    Returns ``(seed_count, queued_count)``. Invalid non-HTTP URLs are skipped
    deliberately because operators often paste broad source lists.
    """

    project_tenant_id = get_project_tenant_id(session, corpus.project_id)
    if corpus.tenant_id != project_tenant_id:
        corpus.tenant_id = project_tenant_id
        session.add(corpus)

    seed_count = 0
    queued_count = 0
    seen_in_call: set[str] = set()
    base_seed_metadata = normalize_seed_metadata(seed_metadata)
    for raw_seed in seed_urls:
        seed_input = _normalize_seed_url_input(
            raw_seed,
            default_seed_kind=seed_kind,
            base_metadata=base_seed_metadata,
        )
        try:
            canonical = canonicalize_url(seed_input.url)
        except UrlRejected:
            continue
        if canonical.url_hash in seen_in_call:
            continue
        seen_in_call.add(canonical.url_hash)
        seed_count += 1

        seed = session.scalars(
            select(WebCorpusSeed)
            .where(WebCorpusSeed.corpus_id == corpus.id)
            .where(WebCorpusSeed.seed_url_hash == canonical.url_hash)
        ).first()
        if seed is None:
            seed = WebCorpusSeed(
                tenant_id=corpus.tenant_id,
                corpus_id=corpus.id,
                project_id=corpus.project_id,
                seed_url=canonical.url,
                seed_url_hash=canonical.url_hash,
                seed_kind=seed_input.seed_kind or seed_kind,
                metadata_json=seed_input.metadata or {},
            )
            session.add(seed)
            session.flush()
        else:
            merged_metadata = merge_seed_metadata(seed.metadata_json, seed_input.metadata)
            seed.seed_kind = seed_input.seed_kind or seed.seed_kind
            seed.metadata_json = merged_metadata
            session.add(seed)

        seed_lineage = seed_lineage_payload(
            seed_id=seed.id,
            seed_kind=seed.seed_kind,
            seed_metadata=seed.metadata_json,
        )

        frontier = _find_frontier_url(session, corpus.id, canonical.url_hash)
        focus_terms = tuple(corpus.default_crawl_config.get("frontier_quality_terms", ()))
        scored = (
            score_seed_url(canonical, focus_terms=focus_terms)
            if seed.seed_kind == "url"
            else score_url_candidate(
                source=None,
                target=canonical,
                link=None,
                focus_terms=focus_terms,
            )
        )
        if frontier is None:
            frontier = WebCrawlUrl(
                tenant_id=corpus.tenant_id,
                corpus_id=corpus.id,
                project_id=corpus.project_id,
                url=canonical.url,
                canonical_url=canonical.url,
                url_hash=canonical.url_hash,
                host=canonical.host,
                depth=0,
                status="queued",
                priority=100,
                frontier_score=scored.score,
                metadata_json=merge_lineage_into_metadata(
                    {
                        "frontier": {
                            "score": scored.score,
                            "signals": scored.signals,
                            "reasons": [*scored.reasons, f"seed_kind:{seed.seed_kind}"],
                            **frontier_budget_metadata(canonical.url, canonical.host),
                        }
                    },
                    seed_lineage,
                ),
            )
            session.add(frontier)
            queued_count += 1
        else:
            frontier.metadata_json = merge_lineage_into_metadata(
                frontier.metadata_json,
                seed_lineage,
            )
            if frontier.status in {"failed", "skipped"}:
                frontier.status = "queued"
                frontier.last_error = None
                queued_count += 1
            session.add(frontier)
    session.flush()
    return seed_count, queued_count


def _normalize_seed_url_input(
    raw_seed: str | Mapping[str, Any] | SeedUrlInput,
    *,
    default_seed_kind: str,
    base_metadata: Mapping[str, Any],
) -> SeedUrlInput:
    if isinstance(raw_seed, SeedUrlInput):
        metadata = {
            **dict(base_metadata),
            **normalize_seed_metadata(raw_seed.metadata),
        }
        return SeedUrlInput(
            url=raw_seed.url,
            seed_kind=raw_seed.seed_kind or default_seed_kind,
            metadata=metadata,
        )
    seed_input = normalize_seed_input(raw_seed, default_seed_kind=default_seed_kind)
    metadata = {
        **dict(base_metadata),
        **normalize_seed_metadata(seed_input.metadata),
    }
    return SeedUrlInput(
        url=seed_input.url,
        seed_kind=seed_input.seed_kind or default_seed_kind,
        metadata=metadata,
    )


def _find_frontier_url(
    session: Session,
    corpus_id: uuid.UUID,
    url_hash: str,
) -> WebCrawlUrl | None:
    return session.scalars(
        select(WebCrawlUrl)
        .where(WebCrawlUrl.corpus_id == corpus_id)
        .where(WebCrawlUrl.url_hash == url_hash)
    ).first()


def queued_frontier_count(session: Session, corpus_id: uuid.UUID) -> int:
    return (
        session.scalar(
            select(func.count())
            .select_from(WebCrawlUrl)
            .where(WebCrawlUrl.corpus_id == corpus_id)
            .where(col(WebCrawlUrl.status) == "queued")
        )
        or 0
    )


def rescore_queued_frontier(
    session: Session,
    *,
    corpus: WebCorpus,
    focus_terms: tuple[str, ...] = (),
    feedback: FrontierFeedback | None = None,
    limit: int | None = None,
) -> int:
    """Recompute generic frontier scores for existing queued URLs."""

    statement = (
        select(WebCrawlUrl)
        .where(WebCrawlUrl.corpus_id == corpus.id)
        .where(WebCrawlUrl.status == "queued")
        .order_by(col(WebCrawlUrl.first_discovered_at).asc())
    )
    if limit is not None:
        if limit < 1:
            raise ValueError("limit must be >= 1")
        statement = statement.limit(limit)

    count = 0
    for frontier in session.scalars(statement):
        try:
            target = canonicalize_url(frontier.canonical_url)
        except UrlRejected:
            continue
        source = (
            session.get(WebCrawlUrl, frontier.source_url_id) if frontier.source_url_id else None
        )
        scored = score_url_candidate(
            source=source,
            target=target,
            link=None,
            focus_terms=focus_terms,
        )
        budget_metadata = frontier_budget_metadata(target.url, target.host)
        adjusted_score, feedback_signals = apply_frontier_feedback(
            score=scored.score,
            source_family=budget_metadata["source_family"],
            page_class=budget_metadata["page_class"],
            feedback=feedback,
        )
        reasons = list(scored.reasons)
        if feedback_signals:
            reasons.append("frontier_feedback")
        frontier.frontier_score = adjusted_score
        frontier.priority = max(frontier.priority, int(adjusted_score * 100))
        frontier.metadata_json = {
            **(frontier.metadata_json or {}),
            "frontier": {
                "score": adjusted_score,
                "signals": {**scored.signals, **feedback_signals},
                "reasons": reasons,
                "rescore": True,
                **budget_metadata,
            },
        }
        session.add(frontier)
        count += 1
    session.flush()
    return count


def reset_stale_fetching_urls(
    session: Session,
    *,
    corpus: WebCorpus,
    older_than_seconds: int,
    limit: int = 10_000,
) -> int:
    """Return stale in-flight frontier rows to the queued state."""

    if older_than_seconds < 1:
        raise ValueError("older_than_seconds must be >= 1")
    if limit < 1:
        raise ValueError("limit must be >= 1")
    cutoff = utcnow() - timedelta(seconds=older_than_seconds)
    statement = (
        select(WebCrawlUrl)
        .where(WebCrawlUrl.corpus_id == corpus.id)
        .where(WebCrawlUrl.status == "fetching")
        .where(WebCrawlUrl.updated_at < cutoff)
        .order_by(col(WebCrawlUrl.updated_at).asc())
        .limit(limit)
    )
    count = 0
    for frontier in session.scalars(statement):
        frontier.status = "queued"
        frontier.last_error = "reset_stale_fetching"
        session.add(frontier)
        count += 1
    session.flush()
    return count
