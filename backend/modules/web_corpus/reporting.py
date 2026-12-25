"""Operational reports for private web corpus campaigns."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import func
from sqlmodel import Session, col, select

from backend.models.web_corpus import (
    WebCorpusClassification,
    WebCorpusDataTable,
    WebCorpusDocument,
    WebCrawlFetch,
    WebCrawlUrl,
)
from backend.models.web_corpus.campaigns import WebCorpusCampaignProfile
from backend.modules.web_corpus.canonical import (
    BOILERPLATE_PAGE_CLASSES,
    CONTENT_PAGE_CLASSES,
    build_canonical_summary,
)
from backend.modules.web_corpus.frontier_classification import (
    page_class_for_url,
    source_family_for_host,
)
from backend.modules.web_corpus.review import evaluate_classification_reviews
from backend.modules.web_corpus.seed_lineage_report import build_seed_lineage_summary


@dataclass(frozen=True)
class WebCorpusReport:
    corpus_id: uuid.UUID
    profile_id: uuid.UUID | None
    frontier_status_counts: dict[str, int]
    fetch_status_counts: dict[str, int]
    classification_action_counts: dict[str, int]
    review_metrics: dict[str, Any]
    materialized_documents: int
    materialized_datatables: int
    fetched_host_count: int
    top_host_successful_fetch_share: float
    top_fetched_hosts: list[dict[str, int | str]] = field(default_factory=list)
    top_fetched_source_families: list[dict[str, int | str]] = field(default_factory=list)
    fetched_page_class_counts: dict[str, int] = field(default_factory=dict)
    queued_page_class_sample: dict[str, Any] = field(default_factory=dict)
    seed_lineage_summary: dict[str, Any] = field(default_factory=dict)
    canonical_summary: dict[str, Any] = field(default_factory=dict)
    quality_summary: dict[str, Any] = field(default_factory=dict)
    totals: dict[str, int] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "corpus_id": str(self.corpus_id),
            "profile_id": str(self.profile_id) if self.profile_id else None,
            "totals": self.totals,
            "frontier_status_counts": self.frontier_status_counts,
            "fetch_status_counts": self.fetch_status_counts,
            "classification_action_counts": self.classification_action_counts,
            "review_metrics": self.review_metrics,
            "materialized_documents": self.materialized_documents,
            "materialized_datatables": self.materialized_datatables,
            "fetched_host_count": self.fetched_host_count,
            "top_host_successful_fetch_share": self.top_host_successful_fetch_share,
            "top_fetched_hosts": self.top_fetched_hosts,
            "top_fetched_source_families": self.top_fetched_source_families,
            "fetched_page_class_counts": self.fetched_page_class_counts,
            "queued_page_class_sample": self.queued_page_class_sample,
            "seed_lineage_summary": self.seed_lineage_summary,
            "canonical_summary": self.canonical_summary,
            "quality_summary": self.quality_summary,
        }


def build_web_corpus_report(
    *,
    session: Session,
    corpus_id: uuid.UUID,
    profile: WebCorpusCampaignProfile | None = None,
    top_host_limit: int = 20,
) -> WebCorpusReport:
    if top_host_limit < 1:
        raise ValueError("top_host_limit must be >= 1")
    frontier_counts = _status_counts(session, WebCrawlUrl.status, WebCrawlUrl.corpus_id, corpus_id)
    fetch_counts = _status_counts(session, WebCrawlFetch.status, WebCrawlFetch.corpus_id, corpus_id)
    action_counts = _classification_action_counts(session, corpus_id, profile)
    document_count = _count(
        session,
        select(func.count())
        .select_from(WebCorpusDocument)
        .where(
            WebCorpusDocument.corpus_id == corpus_id,
            WebCorpusDocument.status == "materialized",
        ),
    )
    table_count = _count(
        session,
        select(func.count())
        .select_from(WebCorpusDataTable)
        .where(
            WebCorpusDataTable.corpus_id == corpus_id,
            WebCorpusDataTable.status == "materialized",
        ),
    )
    successful_fetches = int(fetch_counts.get("success", 0))
    top_hosts = _top_fetched_hosts(session, corpus_id, top_host_limit)
    success_urls = _successful_fetch_urls(session, corpus_id)
    fetched_page_class_counts = _page_class_counts(success_urls)
    canonical_summary = build_canonical_summary(session=session, corpus_id=corpus_id).as_dict()
    return WebCorpusReport(
        corpus_id=corpus_id,
        profile_id=profile.id if profile else None,
        frontier_status_counts=frontier_counts,
        fetch_status_counts=fetch_counts,
        classification_action_counts=action_counts,
        review_metrics=evaluate_classification_reviews(
            session=session,
            corpus_id=corpus_id,
            vertical=profile.vertical if profile else None,
            classifier_key=profile.classifier_key if profile else None,
            classifier_version=profile.classifier_version if profile else None,
        ).as_dict(),
        materialized_documents=document_count,
        materialized_datatables=table_count,
        fetched_host_count=_fetched_host_count(session, corpus_id),
        top_host_successful_fetch_share=_top_host_share(top_hosts, successful_fetches),
        top_fetched_hosts=top_hosts,
        top_fetched_source_families=_top_fetched_source_families(
            session,
            corpus_id,
            top_host_limit,
        ),
        fetched_page_class_counts=fetched_page_class_counts,
        queued_page_class_sample=_queued_page_class_sample(session, corpus_id),
        seed_lineage_summary=build_seed_lineage_summary(session, corpus_id),
        canonical_summary=canonical_summary,
        quality_summary=_quality_summary(
            successful_fetches=successful_fetches,
            fetched_page_class_counts=fetched_page_class_counts,
            canonical_summary=canonical_summary,
        ),
        totals={
            "frontier_urls": sum(frontier_counts.values()),
            "fetches": sum(fetch_counts.values()),
            "successful_fetches": successful_fetches,
            "classifications": sum(action_counts.values()),
            "materialized_assets": document_count + table_count,
        },
    )


def _status_counts(
    session: Session,
    status_column,
    corpus_column,
    corpus_id: uuid.UUID,
) -> dict[str, int]:
    rows = session.exec(
        select(status_column, func.count())
        .where(corpus_column == corpus_id)
        .group_by(status_column)
        .order_by(status_column)
    ).all()
    return {str(status): int(count) for status, count in rows}


def _classification_action_counts(
    session: Session,
    corpus_id: uuid.UUID,
    profile: WebCorpusCampaignProfile | None,
) -> dict[str, int]:
    statement = (
        select(WebCorpusClassification.action, func.count())
        .where(WebCorpusClassification.corpus_id == corpus_id)
        .group_by(WebCorpusClassification.action)
        .order_by(WebCorpusClassification.action)
    )
    if profile is not None:
        statement = statement.where(WebCorpusClassification.vertical == profile.vertical)
        statement = statement.where(
            WebCorpusClassification.classifier_key == profile.classifier_key
        )
        statement = statement.where(
            WebCorpusClassification.classifier_version == profile.classifier_version
        )
    return {str(action): int(count) for action, count in session.exec(statement).all()}


def _fetched_host_count(session: Session, corpus_id: uuid.UUID) -> int:
    return _count(
        session,
        select(func.count(func.distinct(WebCrawlUrl.host)))
        .join(WebCrawlFetch, col(WebCrawlFetch.url_id) == col(WebCrawlUrl.id))
        .where(WebCrawlFetch.corpus_id == corpus_id)
        .where(WebCrawlFetch.status == "success"),
    )


def _top_fetched_hosts(
    session: Session,
    corpus_id: uuid.UUID,
    limit: int,
) -> list[dict[str, int | str]]:
    rows = session.exec(
        select(WebCrawlUrl.host, func.count())
        .join(WebCrawlFetch, col(WebCrawlFetch.url_id) == col(WebCrawlUrl.id))
        .where(WebCrawlFetch.corpus_id == corpus_id)
        .where(WebCrawlFetch.status == "success")
        .group_by(WebCrawlUrl.host)
        .order_by(func.count().desc(), WebCrawlUrl.host)
        .limit(limit)
    ).all()
    return [{"host": str(host), "successful_fetches": int(count)} for host, count in rows]


def _top_fetched_source_families(
    session: Session,
    corpus_id: uuid.UUID,
    limit: int,
) -> list[dict[str, int | str]]:
    host_rows = session.exec(
        select(WebCrawlUrl.host, func.count())
        .join(WebCrawlFetch, col(WebCrawlFetch.url_id) == col(WebCrawlUrl.id))
        .where(WebCrawlFetch.corpus_id == corpus_id)
        .where(WebCrawlFetch.status == "success")
        .group_by(WebCrawlUrl.host)
    ).all()
    counts: dict[str, int] = {}
    for host, count in host_rows:
        family = source_family_for_host(str(host))
        counts[family] = counts.get(family, 0) + int(count)
    return [
        {"source_family": family, "successful_fetches": count}
        for family, count in sorted(counts.items(), key=lambda item: (-item[1], item[0]))[:limit]
    ]


def _successful_fetch_urls(session: Session, corpus_id: uuid.UUID) -> list[str]:
    rows = session.exec(
        select(WebCrawlFetch.final_url)
        .where(WebCrawlFetch.corpus_id == corpus_id)
        .where(WebCrawlFetch.status == "success")
    ).all()
    return [str(url) for url in rows if url]


def _page_class_counts(urls: list[str]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for url in urls:
        page_class = page_class_for_url(url)
        counts[page_class] = counts.get(page_class, 0) + 1
    return dict(sorted(counts.items(), key=lambda item: (-item[1], item[0])))


def _quality_summary(
    *,
    successful_fetches: int,
    fetched_page_class_counts: dict[str, int],
    canonical_summary: dict[str, Any],
) -> dict[str, Any]:
    content_fetches = sum(
        count
        for page_class, count in fetched_page_class_counts.items()
        if page_class in CONTENT_PAGE_CLASSES
    )
    boilerplate_fetches = sum(
        count
        for page_class, count in fetched_page_class_counts.items()
        if page_class in BOILERPLATE_PAGE_CLASSES
    )
    title_fetch_counts = dict(
        canonical_summary.get("title_duplicate_fetch_page_class_counts") or {}
    )
    content_title_duplicate_fetches = sum(
        int(count)
        for page_class, count in title_fetch_counts.items()
        if page_class in CONTENT_PAGE_CLASSES
    )
    boilerplate_title_duplicate_fetches = sum(
        int(count)
        for page_class, count in title_fetch_counts.items()
        if page_class in BOILERPLATE_PAGE_CLASSES
    )
    exact_duplicate_fetches = int(canonical_summary.get("exact_content_duplicate_fetches") or 0)
    title_duplicate_fetches = int(canonical_summary.get("title_duplicate_fetches") or 0)
    return {
        "content_fetches": content_fetches,
        "boilerplate_fetches": boilerplate_fetches,
        "other_fetches": max(successful_fetches - content_fetches - boilerplate_fetches, 0),
        "content_fetch_share": _ratio(content_fetches, successful_fetches),
        "boilerplate_fetch_share": _ratio(boilerplate_fetches, successful_fetches),
        "exact_duplicate_fetch_share": _ratio(exact_duplicate_fetches, successful_fetches),
        "title_duplicate_fetch_share": _ratio(title_duplicate_fetches, successful_fetches),
        "content_title_duplicate_fetches": content_title_duplicate_fetches,
        "boilerplate_title_duplicate_fetches": boilerplate_title_duplicate_fetches,
        "content_title_duplicate_share": _ratio(content_title_duplicate_fetches, content_fetches),
        "boilerplate_title_duplicate_share": _ratio(
            boilerplate_title_duplicate_fetches,
            boilerplate_fetches,
        ),
        "content_page_classes": sorted(CONTENT_PAGE_CLASSES),
        "boilerplate_page_classes": sorted(BOILERPLATE_PAGE_CLASSES),
    }


def _queued_page_class_sample(
    session: Session,
    corpus_id: uuid.UUID,
    *,
    limit: int = 50_000,
) -> dict[str, Any]:
    rows = session.exec(
        select(WebCrawlUrl.canonical_url)
        .where(WebCrawlUrl.corpus_id == corpus_id)
        .where(WebCrawlUrl.status == "queued")
        .order_by(col(WebCrawlUrl.frontier_score).desc())
        .limit(limit)
    ).all()
    return {
        "sampled_count": len(rows),
        "counts": _page_class_counts([str(url) for url in rows if url]),
    }


def _top_host_share(top_hosts: list[dict[str, int | str]], successful_fetches: int) -> float:
    if not top_hosts or successful_fetches <= 0:
        return 0.0
    return int(top_hosts[0]["successful_fetches"]) / successful_fetches


def _ratio(numerator: int, denominator: int) -> float:
    if denominator <= 0:
        return 0.0
    return numerator / denominator


def _count(session: Session, statement) -> int:
    return int(session.scalar(statement) or 0)


__all__ = ["WebCorpusReport", "build_web_corpus_report"]
