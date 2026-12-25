"""Seed-lens reporting for web-corpus crawl provenance."""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session, col, select

from backend.models.web_corpus import WebCorpusDataTable, WebCorpusDocument, WebCrawlUrl
from backend.modules.web_corpus.seed_lineage import seed_groups_for_metadata


def build_seed_lineage_summary(
    session: Session,
    corpus_id: uuid.UUID,
    *,
    limit: int = 50_000,
    top_group_limit: int = 25,
    top_intersection_limit: int = 25,
) -> dict[str, Any]:
    rows = session.exec(
        select(
            WebCrawlUrl.status,
            WebCrawlUrl.host,
            WebCrawlUrl.quality_score,
            WebCrawlUrl.metadata_json,
        )
        .where(WebCrawlUrl.corpus_id == corpus_id)
        .order_by(col(WebCrawlUrl.frontier_score).desc())
        .limit(limit)
    ).all()
    groups: dict[str, dict[str, Any]] = {}
    intersections: dict[tuple[str, ...], int] = {}
    unlabeled_count = 0
    for status, host, quality_score, metadata in rows:
        seed_groups = seed_groups_for_metadata(metadata)
        if not seed_groups:
            unlabeled_count += 1
            continue
        if len(seed_groups) > 1:
            key = tuple(sorted(seed_groups))
            intersections[key] = intersections.get(key, 0) + 1
        for group in seed_groups:
            bucket = groups.setdefault(group, _empty_seed_group(group))
            bucket["frontier_urls"] += 1
            if status == "fetched":
                bucket["fetched_urls"] += 1
            elif status == "queued":
                bucket["queued_urls"] += 1
            if quality_score is not None:
                bucket["quality_total"] += float(quality_score)
                bucket["quality_count"] += 1
            if host:
                bucket["_hosts"].add(str(host))

    materialized_documents = _materialized_seed_group_counts(
        session,
        corpus_id,
        WebCorpusDocument,
    )
    materialized_datatables = _materialized_seed_group_counts(
        session,
        corpus_id,
        WebCorpusDataTable,
    )
    for group, count in materialized_documents.items():
        groups.setdefault(group, _empty_seed_group(group))["materialized_documents"] = count
    for group, count in materialized_datatables.items():
        groups.setdefault(group, _empty_seed_group(group))["materialized_datatables"] = count

    top_groups = [_finalize_seed_group(bucket) for bucket in groups.values()]
    top_groups.sort(
        key=lambda item: (
            -int(item.get("materialized_documents") or 0)
            - int(item.get("materialized_datatables") or 0),
            -int(item.get("fetched_urls") or 0),
            -int(item.get("frontier_urls") or 0),
            str(item.get("seed_group") or ""),
        )
    )
    top_intersections = [
        {"seed_groups": list(groups_key), "frontier_urls": count}
        for groups_key, count in sorted(
            intersections.items(),
            key=lambda item: (-item[1], item[0]),
        )[:top_intersection_limit]
    ]
    return {
        "sampled_frontier_urls": len(rows),
        "unlabeled_frontier_urls": unlabeled_count,
        "top_seed_groups": top_groups[:top_group_limit],
        "top_seed_group_intersections": top_intersections,
    }


def _materialized_seed_group_counts(
    session: Session,
    corpus_id: uuid.UUID,
    model,
) -> dict[str, int]:
    rows = session.exec(
        select(WebCrawlUrl.metadata_json)
        .join(model, col(model.url_id) == col(WebCrawlUrl.id))
        .where(model.corpus_id == corpus_id)
        .where(model.status == "materialized")
    ).all()
    counts: dict[str, int] = {}
    for metadata in rows:
        for group in seed_groups_for_metadata(metadata):
            counts[group] = counts.get(group, 0) + 1
    return counts


def _finalize_seed_group(bucket: dict[str, Any]) -> dict[str, Any]:
    quality_count = int(bucket.pop("quality_count", 0))
    quality_total = float(bucket.pop("quality_total", 0.0))
    hosts = bucket.pop("_hosts", set())
    bucket["host_count"] = len(hosts)
    bucket["avg_quality_score"] = quality_total / quality_count if quality_count else None
    return bucket


def _empty_seed_group(group: str) -> dict[str, Any]:
    return {
        "seed_group": group,
        "frontier_urls": 0,
        "fetched_urls": 0,
        "queued_urls": 0,
        "quality_total": 0.0,
        "quality_count": 0,
        "_hosts": set(),
        "materialized_documents": 0,
        "materialized_datatables": 0,
    }


__all__ = ["build_seed_lineage_summary"]
