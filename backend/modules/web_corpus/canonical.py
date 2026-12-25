"""Canonical duplicate cluster summaries for web corpus reports."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import func
from sqlmodel import Session, col, select

from backend.models.web_corpus import WebCrawlFetch, WebCrawlUrl
from backend.modules.web_corpus.frontier_classification import (
    page_class_for_url,
    source_family_for_host,
)

CONTENT_PAGE_CLASSES = frozenset({"article", "document", "page", "profile", "structured"})
BOILERPLATE_PAGE_CLASSES = frozenset(
    {"archive_capture", "archive_listing", "home", "listing", "media", "sitemap", "utility"}
)


@dataclass(frozen=True)
class WebCorpusCanonicalSummary:
    exact_content_duplicate_clusters: int
    exact_content_duplicate_fetches: int
    largest_exact_content_cluster: int
    title_duplicate_clusters: int
    title_duplicate_fetches: int
    largest_title_cluster: int
    title_sampled_fetches: int
    title_sample_limit: int
    title_duplicate_cluster_page_class_counts: dict[str, int] = field(default_factory=dict)
    title_duplicate_fetch_page_class_counts: dict[str, int] = field(default_factory=dict)
    title_duplicate_fetch_source_family_counts: dict[str, int] = field(default_factory=dict)
    content_title_duplicate_fetch_source_family_counts: dict[str, int] = field(
        default_factory=dict
    )
    boilerplate_title_duplicate_fetch_source_family_counts: dict[str, int] = field(
        default_factory=dict
    )
    top_exact_content_clusters: list[dict[str, Any]] = field(default_factory=list)
    top_title_clusters: list[dict[str, Any]] = field(default_factory=list)
    top_content_title_clusters: list[dict[str, Any]] = field(default_factory=list)
    top_boilerplate_title_clusters: list[dict[str, Any]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "exact_content_duplicate_clusters": self.exact_content_duplicate_clusters,
            "exact_content_duplicate_fetches": self.exact_content_duplicate_fetches,
            "largest_exact_content_cluster": self.largest_exact_content_cluster,
            "title_duplicate_clusters": self.title_duplicate_clusters,
            "title_duplicate_fetches": self.title_duplicate_fetches,
            "largest_title_cluster": self.largest_title_cluster,
            "title_sampled_fetches": self.title_sampled_fetches,
            "title_sample_limit": self.title_sample_limit,
            "title_duplicate_cluster_page_class_counts": (
                self.title_duplicate_cluster_page_class_counts
            ),
            "title_duplicate_fetch_page_class_counts": self.title_duplicate_fetch_page_class_counts,
            "title_duplicate_fetch_source_family_counts": (
                self.title_duplicate_fetch_source_family_counts
            ),
            "content_title_duplicate_fetch_source_family_counts": (
                self.content_title_duplicate_fetch_source_family_counts
            ),
            "boilerplate_title_duplicate_fetch_source_family_counts": (
                self.boilerplate_title_duplicate_fetch_source_family_counts
            ),
            "top_exact_content_clusters": self.top_exact_content_clusters,
            "top_title_clusters": self.top_title_clusters,
            "top_content_title_clusters": self.top_content_title_clusters,
            "top_boilerplate_title_clusters": self.top_boilerplate_title_clusters,
        }


def build_canonical_summary(
    *,
    session: Session,
    corpus_id: uuid.UUID,
    cluster_limit: int = 20,
    title_sample_limit: int = 100_000,
) -> WebCorpusCanonicalSummary:
    if cluster_limit < 1:
        raise ValueError("cluster_limit must be >= 1")
    if title_sample_limit < 1:
        raise ValueError("title_sample_limit must be >= 1")

    exact_cluster_count, exact_duplicate_fetches, largest_exact_cluster = (
        _exact_content_cluster_stats(session, corpus_id)
    )
    top_exact_hashes = _top_exact_content_hashes(session, corpus_id, cluster_limit)
    exact_rows_by_hash = _fetch_rows_for_content_hashes(session, corpus_id, top_exact_hashes)
    top_exact_clusters = [
        _cluster_payload(
            cluster_key=content_hash,
            rows=rows,
        )
        for content_hash in top_exact_hashes
        if (rows := exact_rows_by_hash.get(content_hash))
    ]
    title_summary = _title_cluster_summary(
        session=session,
        corpus_id=corpus_id,
        cluster_limit=cluster_limit,
        sample_limit=title_sample_limit,
    )

    return WebCorpusCanonicalSummary(
        exact_content_duplicate_clusters=exact_cluster_count,
        exact_content_duplicate_fetches=exact_duplicate_fetches,
        largest_exact_content_cluster=largest_exact_cluster,
        title_duplicate_clusters=title_summary["duplicate_clusters"],
        title_duplicate_fetches=title_summary["duplicate_fetches"],
        largest_title_cluster=title_summary["largest_cluster"],
        title_sampled_fetches=title_summary["sampled_fetches"],
        title_sample_limit=title_sample_limit,
        title_duplicate_cluster_page_class_counts=title_summary["cluster_page_class_counts"],
        title_duplicate_fetch_page_class_counts=title_summary["fetch_page_class_counts"],
        title_duplicate_fetch_source_family_counts=title_summary["source_family_fetch_counts"],
        content_title_duplicate_fetch_source_family_counts=title_summary[
            "content_source_family_fetch_counts"
        ],
        boilerplate_title_duplicate_fetch_source_family_counts=title_summary[
            "boilerplate_source_family_fetch_counts"
        ],
        top_exact_content_clusters=top_exact_clusters,
        top_title_clusters=title_summary["top_clusters"],
        top_content_title_clusters=title_summary["top_content_clusters"],
        top_boilerplate_title_clusters=title_summary["top_boilerplate_clusters"],
    )


def _exact_content_cluster_counts(corpus_id: uuid.UUID):
    return (
        select(
            col(WebCrawlFetch.content_hash).label("content_hash"),
            func.count().label("fetch_count"),
        )
        .where(WebCrawlFetch.corpus_id == corpus_id)
        .where(WebCrawlFetch.status == "success")
        .where(col(WebCrawlFetch.content_hash).is_not(None))
        .group_by(WebCrawlFetch.content_hash)
        .having(func.count() > 1)
    )


def _exact_content_cluster_stats(session: Session, corpus_id: uuid.UUID) -> tuple[int, int, int]:
    clusters = _exact_content_cluster_counts(corpus_id).subquery()
    row = session.exec(
        select(
            func.count(),
            func.coalesce(func.sum(clusters.c.fetch_count), 0),
            func.coalesce(func.max(clusters.c.fetch_count), 0),
        ).select_from(clusters)
    ).one()
    cluster_count, duplicate_fetches, largest_cluster = row
    return int(cluster_count), int(duplicate_fetches), int(largest_cluster)


def _top_exact_content_hashes(
    session: Session,
    corpus_id: uuid.UUID,
    limit: int,
) -> list[str]:
    clusters = _exact_content_cluster_counts(corpus_id).subquery()
    rows = session.exec(
        select(clusters.c.content_hash)
        .select_from(clusters)
        .order_by(clusters.c.fetch_count.desc(), clusters.c.content_hash)
        .limit(limit)
    ).all()
    return [str(content_hash) for content_hash in rows]


def _fetch_rows_for_content_hashes(
    session: Session,
    corpus_id: uuid.UUID,
    content_hashes: list[str],
) -> dict[str, list[tuple[WebCrawlFetch, str]]]:
    if not content_hashes:
        return {}
    rows = session.exec(
        select(WebCrawlFetch, WebCrawlUrl.host)
        .join(WebCrawlUrl, col(WebCrawlUrl.id) == col(WebCrawlFetch.url_id))
        .where(WebCrawlFetch.corpus_id == corpus_id)
        .where(WebCrawlFetch.status == "success")
        .where(col(WebCrawlFetch.content_hash).in_(content_hashes))
        .order_by(
            WebCrawlFetch.content_hash,
            col(WebCrawlFetch.quality_score).desc().nulls_last(),
            col(WebCrawlFetch.extracted_text_chars).desc(),
            col(WebCrawlFetch.fetched_at).asc(),
        )
    ).all()
    rows_by_hash: dict[str, list[tuple[WebCrawlFetch, str]]] = {}
    for fetch, host in rows:
        if fetch.content_hash:
            rows_by_hash.setdefault(fetch.content_hash, []).append((fetch, str(host)))
    return rows_by_hash


def _title_cluster_summary(
    *,
    session: Session,
    corpus_id: uuid.UUID,
    cluster_limit: int,
    sample_limit: int,
) -> dict[str, Any]:
    rows = session.exec(
        select(WebCrawlFetch, WebCrawlUrl.host)
        .join(WebCrawlUrl, col(WebCrawlUrl.id) == col(WebCrawlFetch.url_id))
        .where(WebCrawlFetch.corpus_id == corpus_id)
        .where(WebCrawlFetch.status == "success")
        .where(col(WebCrawlFetch.title).is_not(None))
        .order_by(
            col(WebCrawlFetch.quality_score).desc().nulls_last(),
            col(WebCrawlFetch.extracted_text_chars).desc(),
            col(WebCrawlFetch.fetched_at).asc(),
        )
        .limit(sample_limit)
    ).all()

    clusters: dict[str, list[tuple[WebCrawlFetch, str]]] = {}
    for fetch, host in rows:
        normalized_title = _normalize_title(fetch.title or "")
        if normalized_title:
            clusters.setdefault(normalized_title, []).append((fetch, str(host)))
    duplicate_clusters = [
        (title, cluster) for title, cluster in clusters.items() if len(cluster) > 1
    ]
    duplicate_clusters.sort(key=lambda item: (-len(item[1]), item[0]))
    payloads = [
        _cluster_payload(cluster_key=title, rows=cluster)
        for title, cluster in duplicate_clusters
    ]
    return {
        "duplicate_clusters": len(duplicate_clusters),
        "duplicate_fetches": sum(len(cluster) for _, cluster in duplicate_clusters),
        "largest_cluster": max((len(cluster) for _, cluster in duplicate_clusters), default=0),
        "sampled_fetches": len(rows),
        "cluster_page_class_counts": _page_class_cluster_counts(payloads),
        "fetch_page_class_counts": _page_class_fetch_counts(payloads),
        "source_family_fetch_counts": _source_family_fetch_counts(duplicate_clusters),
        "content_source_family_fetch_counts": _source_family_fetch_counts(
            duplicate_clusters,
            quality_bucket="content",
        ),
        "boilerplate_source_family_fetch_counts": _source_family_fetch_counts(
            duplicate_clusters,
            quality_bucket="boilerplate",
        ),
        "top_clusters": payloads[:cluster_limit],
        "top_content_clusters": _top_clusters_for_quality_bucket(
            payloads,
            "content",
            cluster_limit,
        ),
        "top_boilerplate_clusters": _top_clusters_for_quality_bucket(
            payloads,
            "boilerplate",
            cluster_limit,
        ),
    }


def _cluster_payload(
    *,
    cluster_key: str,
    rows: list[tuple[WebCrawlFetch, str]],
) -> dict[str, Any]:
    representative = rows[0][0]
    hosts = sorted({host for _, host in rows if host})
    source_families = sorted({source_family_for_host(host) for host in hosts})
    urls = _unique_strings(fetch.final_url or fetch.requested_url for fetch, _ in rows)
    page_class_counts = _page_class_counts(urls)
    page_class = _dominant_page_class(page_class_counts)
    return {
        "cluster_key": cluster_key,
        "size": len(rows),
        "unique_url_count": len(urls),
        "representative_fetch_id": str(representative.id),
        "representative_url": representative.final_url or representative.requested_url,
        "representative_title": representative.title,
        "hosts": hosts[:20],
        "host_count": len(hosts),
        "source_families": source_families[:20],
        "source_family_count": len(source_families),
        "page_class": page_class,
        "page_class_counts": page_class_counts,
        "quality_bucket": _quality_bucket(page_class),
        "sample_urls": urls[:10],
    }


def _normalize_title(title: str) -> str:
    normalized = " ".join(title.lower().split())
    for separator in (" | ", " - ", " \u2013 ", " \u2014 "):
        if separator in normalized:
            normalized = normalized.split(separator, 1)[0].strip()
    return normalized


def _unique_strings(values) -> list[str]:
    seen: set[str] = set()
    unique: list[str] = []
    for value in values:
        if value and value not in seen:
            seen.add(value)
            unique.append(str(value))
    return unique


def _page_class_counts(urls: list[str]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for url in urls:
        page_class = page_class_for_url(url)
        counts[page_class] = counts.get(page_class, 0) + 1
    return dict(sorted(counts.items(), key=lambda item: (-item[1], item[0])))


def _dominant_page_class(counts: dict[str, int]) -> str:
    if not counts:
        return "unknown"
    return next(iter(counts))


def _quality_bucket(page_class: str) -> str:
    if page_class in CONTENT_PAGE_CLASSES:
        return "content"
    if page_class in BOILERPLATE_PAGE_CLASSES:
        return "boilerplate"
    return "other"


def _page_class_cluster_counts(clusters: list[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for cluster in clusters:
        page_class = str(cluster.get("page_class") or "unknown")
        counts[page_class] = counts.get(page_class, 0) + 1
    return dict(sorted(counts.items(), key=lambda item: (-item[1], item[0])))


def _page_class_fetch_counts(clusters: list[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for cluster in clusters:
        page_class = str(cluster.get("page_class") or "unknown")
        counts[page_class] = counts.get(page_class, 0) + int(cluster.get("size") or 0)
    return dict(sorted(counts.items(), key=lambda item: (-item[1], item[0])))


def _source_family_fetch_counts(
    duplicate_clusters: list[tuple[str, list[tuple[WebCrawlFetch, str]]]],
    *,
    quality_bucket: str | None = None,
) -> dict[str, int]:
    counts: dict[str, int] = {}
    for _, rows in duplicate_clusters:
        urls = _unique_strings(fetch.final_url or fetch.requested_url for fetch, _ in rows)
        page_class = _dominant_page_class(_page_class_counts(urls))
        if quality_bucket is not None and _quality_bucket(page_class) != quality_bucket:
            continue
        for _, host in rows:
            source_family = source_family_for_host(host)
            counts[source_family] = counts.get(source_family, 0) + 1
    return dict(sorted(counts.items(), key=lambda item: (-item[1], item[0])))


def _top_clusters_for_quality_bucket(
    clusters: list[dict[str, Any]],
    quality_bucket: str,
    limit: int,
) -> list[dict[str, Any]]:
    return [
        cluster
        for cluster in clusters
        if cluster.get("quality_bucket") == quality_bucket
    ][:limit]


__all__ = [
    "BOILERPLATE_PAGE_CLASSES",
    "CONTENT_PAGE_CLASSES",
    "WebCorpusCanonicalSummary",
    "build_canonical_summary",
]
