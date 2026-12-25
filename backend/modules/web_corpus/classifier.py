"""Auditable page classifier for web corpus vertical campaigns."""

from __future__ import annotations

import time
import uuid
from collections import Counter
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from sqlalchemy import func
from sqlmodel import Session, col, select

import backend.modules.web_corpus.classifier_features as features
from backend.models.base import utcnow
from backend.models.pipelines.pipeline_runs import PipelineRun
from backend.models.web_corpus import (
    WebCorpus,
    WebCorpusClassification,
    WebCrawlFetch,
)
from backend.modules.object_storage.base import ObjectStorageBackend
from backend.modules.web_corpus.document_materializer import LoadedWebPage, load_or_extract_page

CLASSIFIER_KEY = "web_corpus_page_classifier"
CLASSIFIER_VERSION = "profile_terms_v2"
CLASSIFICATION_PIPELINE_TYPE = "web_corpus_classification"


@dataclass(frozen=True)
class WebCorpusClassificationConfig:
    vertical: str = "general"
    limit: int = 1_000
    run_id: uuid.UUID | None = None
    focus_terms: tuple[str, ...] = ()
    negative_terms: tuple[str, ...] = ()
    label_terms: dict[str, tuple[str, ...]] = field(default_factory=dict)
    min_quality_score: float = 0.0
    label_threshold: float = 0.18
    document_threshold: float = 0.58
    table_threshold: float = 0.62
    noise_threshold: float = 0.70
    min_action_relevance: float = 0.35
    random_sample: bool = False
    review_sample_rate: float = 0.10
    force_refresh: bool = False
    classifier_key: str = CLASSIFIER_KEY
    classifier_version: str = CLASSIFIER_VERSION
    profile_id: uuid.UUID | None = None
    profile_name: str | None = None
    profile_hash: str | None = None

    def normalized(self) -> "WebCorpusClassificationConfig":
        if self.limit < 1:
            raise ValueError("limit must be >= 1")
        if not 0 <= self.min_quality_score <= 1:
            raise ValueError("min_quality_score must be between 0 and 1")
        if not 0 <= self.label_threshold <= 1:
            raise ValueError("label_threshold must be between 0 and 1")
        if not 0 <= self.document_threshold <= 1:
            raise ValueError("document_threshold must be between 0 and 1")
        if not 0 <= self.table_threshold <= 1:
            raise ValueError("table_threshold must be between 0 and 1")
        if not 0 <= self.noise_threshold <= 1:
            raise ValueError("noise_threshold must be between 0 and 1")
        if not 0 <= self.min_action_relevance <= 1:
            raise ValueError("min_action_relevance must be between 0 and 1")
        if not 0 <= self.review_sample_rate <= 1:
            raise ValueError("review_sample_rate must be between 0 and 1")
        focus_terms = features.normalize_terms(self.focus_terms)
        negative_terms = features.normalize_terms(self.negative_terms)
        label_terms = {
            " ".join(label.lower().split()): features.normalize_terms(tuple(terms))
            for label, terms in self.label_terms.items()
            if label.strip() and terms
        }
        return WebCorpusClassificationConfig(
            vertical=" ".join(self.vertical.lower().split()) or "general",
            limit=self.limit,
            run_id=self.run_id,
            focus_terms=focus_terms,
            negative_terms=negative_terms,
            label_terms=label_terms,
            min_quality_score=self.min_quality_score,
            label_threshold=self.label_threshold,
            document_threshold=self.document_threshold,
            table_threshold=self.table_threshold,
            noise_threshold=self.noise_threshold,
            min_action_relevance=self.min_action_relevance,
            random_sample=self.random_sample,
            review_sample_rate=self.review_sample_rate,
            force_refresh=self.force_refresh,
            classifier_key=self.classifier_key,
            classifier_version=self.classifier_version,
            profile_id=self.profile_id,
            profile_name=self.profile_name,
            profile_hash=self.profile_hash,
        )


@dataclass(frozen=True)
class PageClassification:
    action: str
    confidence: float
    labels: tuple[str, ...]
    scores: dict[str, float]
    features: dict[str, int | float | str | bool]
    reasons: tuple[str, ...]

    @property
    def frozen_labels(self) -> tuple[str, ...]:
        return tuple(self.labels)


@dataclass(frozen=True)
class WebCorpusClassificationResult:
    pipeline_run_id: uuid.UUID
    processed_count: int
    classified_count: int
    failed_count: int
    action_counts: dict[str, int] = field(default_factory=dict)
    label_counts: dict[str, int] = field(default_factory=dict)


def classify_loaded_page(
    *,
    fetch: WebCrawlFetch,
    page: LoadedWebPage,
    config: WebCorpusClassificationConfig | None = None,
) -> PageClassification:
    """Classify one extracted page into vertical labels and product actions."""

    normalized = (config or WebCorpusClassificationConfig()).normalized()
    url = fetch.final_url or fetch.requested_url
    host = urlsplit(url).netloc.lower()
    text = _joined_text(fetch=fetch, page=page)
    discovery_payload = _is_discovery_payload(fetch=fetch)
    text_tokens = features.tokens(text)
    path_tokens = features.tokens(urlsplit(url).path.replace("/", " "))
    all_tokens = text_tokens | path_tokens | features.tokens(host.replace(".", " "))
    tables = features.table_payloads(page.structured)
    table_tokens = features.table_tokens(tables)
    profile_terms = set(normalized.focus_terms)
    label_scores = _label_scores(
        all_tokens=all_tokens,
        table_tokens=table_tokens,
        label_terms=normalized.label_terms,
    )
    relevance = features.score_terms(all_tokens, profile_terms, 0.08)
    label_relevance = max(label_scores.values(), default=0.0)
    relevance = max(relevance, label_relevance)
    table_semantic_score = max(
        features.score_terms(table_tokens, profile_terms, 0.10),
        label_relevance,
    )
    table_score = features.clamp(
        features.table_structure_score(tables) * 0.70 + table_semantic_score * 0.50
    )
    noise_score = features.score_terms(all_tokens, set(normalized.negative_terms), 0.10)
    if discovery_payload:
        noise_score = max(noise_score, 0.75)
    document_score = features.clamp(
        page.quality_score * 0.65 + relevance * 0.35 - noise_score * 0.35
    )

    labels = _labels(
        vertical=normalized.vertical,
        relevance=relevance,
        table_score=table_score,
        label_scores=label_scores,
        noise_score=noise_score,
        label_threshold=normalized.label_threshold,
        noise_threshold=normalized.noise_threshold,
    )
    action, reasons = _action(
        relevance=relevance,
        document_score=document_score,
        table_score=table_score,
        noise_score=noise_score,
        quality_score=page.quality_score,
        text_chars=len(page.markdown),
        document_threshold=normalized.document_threshold,
        table_threshold=normalized.table_threshold,
        noise_threshold=normalized.noise_threshold,
        min_action_relevance=normalized.min_action_relevance,
        discovery_payload=discovery_payload,
    )
    confidence = _confidence(
        action_name=action,
        relevance=relevance,
        document_score=document_score,
        table_score=table_score,
        noise_score=noise_score,
    )
    return PageClassification(
        action=action,
        confidence=confidence,
        labels=labels,
        scores={
            "relevance": relevance,
            "document": document_score,
            "table": table_score,
            "noise": noise_score,
            **label_scores,
        },
        features={
            "host": host,
            "quality_score": page.quality_score,
            "text_chars": len(page.markdown),
            "table_count": len(tables),
            "table_rows": sum(features.positive_int(table.get("row_count")) for table in tables),
            "table_columns": sum(
                features.positive_int(table.get("column_count")) for table in tables
            ),
            "status_code": fetch.status_code or 0,
            "discovery_payload": discovery_payload,
        },
        reasons=reasons,
    )


def sync_corpus_classifications(
    *,
    session: Session,
    storage: ObjectStorageBackend,
    corpus_id: uuid.UUID,
    config: WebCorpusClassificationConfig | None = None,
) -> WebCorpusClassificationResult:
    normalized = (config or WebCorpusClassificationConfig()).normalized()
    corpus = session.get(WebCorpus, corpus_id)
    if corpus is None:
        raise ValueError(f"web corpus {corpus_id} does not exist")
    if corpus.archived_at is not None:
        raise ValueError(f"web corpus {corpus_id} is archived")

    started = time.monotonic()
    pipeline_run = PipelineRun(
        tenant_id=corpus.tenant_id,
        project_id=corpus.project_id,
        pipeline_type=CLASSIFICATION_PIPELINE_TYPE,
        status="running",
        total_items=normalized.limit,
        started_at=utcnow(),
        metrics={
            "corpus_id": str(corpus.id),
            "vertical": normalized.vertical,
            "classifier_key": normalized.classifier_key,
            "classifier_version": normalized.classifier_version,
        },
    )
    session.add(pipeline_run)
    session.commit()
    session.refresh(pipeline_run)

    processed = 0
    classified = 0
    failed = 0
    action_counts: Counter[str] = Counter()
    label_counts: Counter[str] = Counter()
    for fetch in _candidate_fetches(session, corpus, normalized):
        processed += 1
        try:
            page = load_or_extract_page(
                storage=storage,
                corpus=corpus,
                fetch=fetch,
                focus_terms=normalized.focus_terms,
                force_refresh=normalized.force_refresh,
            )
            if page is None or page.quality_score < normalized.min_quality_score:
                continue
            classification = classify_loaded_page(fetch=fetch, page=page, config=normalized)
            _record_classification(
                session,
                corpus=corpus,
                fetch=fetch,
                pipeline_run=pipeline_run,
                config=normalized,
                classification=classification,
            )
        except Exception:
            session.rollback()
            failed += 1
            continue
        classified += 1
        action_counts[classification.action] += 1
        label_counts.update(classification.frozen_labels)
        session.commit()

    pipeline_run = session.get(PipelineRun, pipeline_run.id) or pipeline_run
    pipeline_run.status = "completed"
    pipeline_run.processed_items = classified
    pipeline_run.failed_items = failed
    pipeline_run.skipped_items = max(0, processed - classified - failed)
    pipeline_run.completed_at = utcnow()
    pipeline_run.elapsed_seconds = round(time.monotonic() - started, 3)
    pipeline_run.metrics = {
        **dict(pipeline_run.metrics or {}),
        "candidate_fetches_seen": processed,
        "action_counts": dict(action_counts),
        "label_counts": dict(label_counts),
    }
    session.add(pipeline_run)
    session.commit()
    return WebCorpusClassificationResult(
        pipeline_run_id=pipeline_run.id,
        processed_count=processed,
        classified_count=classified,
        failed_count=failed,
        action_counts=dict(action_counts),
        label_counts=dict(label_counts),
    )


def _candidate_fetches(
    session: Session,
    corpus: WebCorpus,
    config: WebCorpusClassificationConfig,
) -> list[WebCrawlFetch]:
    statement = (
        select(WebCrawlFetch)
        .where(WebCrawlFetch.corpus_id == corpus.id)
        .where(WebCrawlFetch.status == "success")
        .limit(config.limit)
    )
    if config.run_id is not None:
        statement = statement.where(WebCrawlFetch.run_id == config.run_id)
    if config.random_sample:
        statement = statement.order_by(func.random())
    else:
        statement = statement.order_by(
            col(WebCrawlFetch.quality_score).desc().nulls_last(),
            col(WebCrawlFetch.extracted_text_chars).desc(),
            col(WebCrawlFetch.fetched_at).asc(),
        )
    return list(session.scalars(statement).all())


def _record_classification(
    session: Session,
    *,
    corpus: WebCorpus,
    fetch: WebCrawlFetch,
    pipeline_run: PipelineRun,
    config: WebCorpusClassificationConfig,
    classification: PageClassification,
) -> None:
    existing = session.scalars(
        select(WebCorpusClassification)
        .where(WebCorpusClassification.corpus_id == corpus.id)
        .where(WebCorpusClassification.fetch_id == fetch.id)
        .where(WebCorpusClassification.classifier_key == config.classifier_key)
        .where(WebCorpusClassification.classifier_version == config.classifier_version)
        .where(WebCorpusClassification.vertical == config.vertical)
    ).first()
    row = existing or WebCorpusClassification(
        tenant_id=corpus.tenant_id,
        corpus_id=corpus.id,
        project_id=corpus.project_id,
        fetch_id=fetch.id,
        url_id=fetch.url_id,
        classifier_key=config.classifier_key,
        classifier_version=config.classifier_version,
        vertical=config.vertical,
        action=classification.action,
    )
    scores = classification.scores
    row.pipeline_run_id = pipeline_run.id
    row.action = classification.action
    row.confidence = classification.confidence
    row.relevance_score = scores["relevance"]
    row.document_score = scores["document"]
    row.table_score = scores["table"]
    row.noise_score = scores["noise"]
    row.quality_score = fetch.quality_score
    row.labels_json = list(classification.labels)
    row.scores_json = scores
    row.feature_json = dict(classification.features)
    row.reasons_json = list(classification.reasons)
    row.sampled_for_review = features.sampled(fetch.id, config.review_sample_rate)
    row.classified_at = utcnow()
    row.metadata_json = {
        "source_url": fetch.final_url or fetch.requested_url,
        "title": fetch.title,
        "status_code": fetch.status_code,
        "campaign_profile": {
            "id": str(config.profile_id) if config.profile_id else None,
            "name": config.profile_name,
            "hash": config.profile_hash,
        },
    }
    session.add(row)


def _joined_text(*, fetch: WebCrawlFetch, page: LoadedWebPage) -> str:
    parts = [
        fetch.final_url or fetch.requested_url,
        fetch.title or "",
        str(page.structured.get("title") or ""),
        page.markdown[:30_000],
    ]
    return " ".join(parts).lower()


def _is_discovery_payload(*, fetch: WebCrawlFetch) -> bool:
    url = fetch.final_url or fetch.requested_url
    parts = urlsplit(url)
    content_type = (fetch.content_type or "").lower()
    path = parts.path.lower()
    if "xml" not in content_type and "feed" not in content_type:
        return False
    discovery_terms = ("sitemap", "rss", "atom", "feed", "googlenews", "googlevideos")
    return any(term in path for term in discovery_terms)


def _label_scores(
    *,
    all_tokens: set[str],
    table_tokens: set[str],
    label_terms: dict[str, tuple[str, ...]],
) -> dict[str, float]:
    scores: dict[str, float] = {}
    for label, terms in label_terms.items():
        scores[label] = features.score_terms(all_tokens | table_tokens, set(terms), 0.10)
    return scores


def _labels(
    *,
    vertical: str,
    relevance: float,
    table_score: float,
    label_scores: dict[str, float],
    noise_score: float,
    label_threshold: float,
    noise_threshold: float,
) -> tuple[str, ...]:
    values: list[str] = []
    if relevance >= label_threshold:
        values.append(vertical)
    values.extend(label for label, score in label_scores.items() if score >= label_threshold)
    if table_score >= label_threshold:
        values.append("structured_table_candidate")
    if noise_score >= noise_threshold:
        values.append("low_value_noise")
    return tuple(dict.fromkeys(values or ["uncertain"]))


def _action(
    *,
    relevance: float,
    document_score: float,
    table_score: float,
    noise_score: float,
    quality_score: float,
    text_chars: int,
    document_threshold: float,
    table_threshold: float,
    noise_threshold: float,
    min_action_relevance: float,
    discovery_payload: bool,
) -> tuple[str, tuple[str, ...]]:
    if discovery_payload:
        return "store_raw_only", ("discovery_payload",)
    if noise_score >= noise_threshold and relevance < min_action_relevance:
        return "store_raw_only", ("high_noise_low_relevance",)
    if table_score >= table_threshold and relevance >= min_action_relevance:
        return "materialize_table", ("high_value_table",)
    if document_score >= document_threshold and quality_score >= 0.45 and text_chars >= 500:
        return "materialize_document", ("high_document_score",)
    if relevance >= min_action_relevance and noise_score < noise_threshold:
        return "store_raw_only", ("vertical_relevant_but_not_asset_ready",)
    return "store_raw_only", ("low_asset_value",)


def _confidence(
    *,
    action_name: str,
    relevance: float,
    document_score: float,
    table_score: float,
    noise_score: float,
) -> float:
    if action_name == "materialize_table":
        return features.clamp(table_score - max(noise_score * 0.4, 0.15) + relevance * 0.2)
    if action_name == "materialize_document":
        return features.clamp(document_score - noise_score * 0.35)
    return features.clamp(max(noise_score, 1 - max(relevance, document_score, table_score)))


__all__ = [
    "CLASSIFICATION_PIPELINE_TYPE",
    "CLASSIFIER_KEY",
    "CLASSIFIER_VERSION",
    "PageClassification",
    "WebCorpusClassificationConfig",
    "WebCorpusClassificationResult",
    "classify_loaded_page",
    "sync_corpus_classifications",
]
