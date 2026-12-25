"""Bounded materialization of web corpus fetches into Lodge assets."""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from backend.models.assets.edges import EmitterEnvelope
from backend.models.base import utcnow
from backend.models.documents.documents import Document
from backend.models.pipelines.pipeline_run_outputs import PipelineRunOutput
from backend.models.pipelines.pipeline_runs import PipelineAuditEntry, PipelineRun
from backend.models.web_corpus import WebCorpus, WebCorpusDocument, WebCrawlFetch
from backend.modules.assets import AssetKind
from backend.modules.lineage.service import record_edge
from backend.modules.object_storage.base import ObjectStorageBackend
from backend.modules.web_corpus.classification_filter import (
    ClassificationFetchFilter,
    matching_classified_fetch_ids,
)
from backend.modules.web_corpus.document_materializer import (
    DEFAULT_CHUNK_CHARS,
    create_document_asset,
    load_or_extract_page,
)
from backend.modules.web_corpus.ontology_bridge import (
    publish_web_corpus_document_chunks_materialized,
)

DOCUMENT_SYNC_PIPELINE_TYPE = "web_corpus_sync"


@dataclass(frozen=True)
class WebCorpusSyncConfig:
    limit: int = 1_000
    min_quality_score: float = 0.5
    run_id: uuid.UUID | None = None
    focus_terms: tuple[str, ...] = ()
    chunk_chars: int = DEFAULT_CHUNK_CHARS
    candidate_multiplier: int = 3
    classification_filter: ClassificationFetchFilter = field(
        default_factory=ClassificationFetchFilter
    )

    def normalized(self) -> "WebCorpusSyncConfig":
        if self.limit < 1:
            raise ValueError("limit must be >= 1")
        if not 0 <= self.min_quality_score <= 1:
            raise ValueError("min_quality_score must be between 0 and 1")
        if self.chunk_chars < 500:
            raise ValueError("chunk_chars must be >= 500")
        if self.candidate_multiplier < 1:
            raise ValueError("candidate_multiplier must be >= 1")
        focus_terms = tuple(
            sorted({" ".join(term.lower().split()) for term in self.focus_terms if term.strip()})
        )
        return WebCorpusSyncConfig(
            limit=self.limit,
            min_quality_score=self.min_quality_score,
            run_id=self.run_id,
            focus_terms=focus_terms,
            chunk_chars=self.chunk_chars,
            candidate_multiplier=self.candidate_multiplier,
            classification_filter=self.classification_filter.normalized(),
        )


@dataclass(frozen=True)
class WebCorpusSyncResult:
    pipeline_run_id: uuid.UUID
    processed_count: int
    materialized_count: int
    deduplicated_count: int
    skipped_count: int
    failed_count: int


def sync_corpus_documents(
    *,
    session: Session,
    storage: ObjectStorageBackend,
    corpus_id: uuid.UUID,
    config: WebCorpusSyncConfig | None = None,
) -> WebCorpusSyncResult:
    """Materialize high-quality fetches from a corpus into Document assets."""

    sync_config = (config or WebCorpusSyncConfig()).normalized()
    corpus = session.get(WebCorpus, corpus_id)
    if corpus is None:
        raise ValueError(f"web corpus {corpus_id} does not exist")
    if corpus.archived_at is not None:
        raise ValueError(f"web corpus {corpus_id} is archived")

    start = time.monotonic()
    pipeline_run = PipelineRun(
        tenant_id=corpus.tenant_id,
        project_id=corpus.project_id,
        pipeline_type=DOCUMENT_SYNC_PIPELINE_TYPE,
        status="running",
        total_items=sync_config.limit,
        started_at=utcnow(),
        metrics={
            "corpus_id": str(corpus.id),
            "min_quality_score": sync_config.min_quality_score,
        },
    )
    session.add(pipeline_run)
    session.commit()
    session.refresh(pipeline_run)

    materialized = 0
    deduplicated = 0
    skipped = 0
    failed = 0
    processed = 0

    try:
        for fetch in _candidate_fetches(session, corpus, sync_config):
            if materialized >= sync_config.limit:
                break
            processed += 1
            fetch_id = fetch.id
            fetch_url = fetch.final_url or fetch.requested_url
            fetch_status_code = fetch.status_code
            try:
                outcome = _sync_fetch(
                    session=session,
                    storage=storage,
                    corpus=corpus,
                    fetch=fetch,
                    pipeline_run=pipeline_run,
                    config=sync_config,
                )
            except Exception as exc:
                session.rollback()
                pipeline_run = session.get(PipelineRun, pipeline_run.id) or pipeline_run
                failed += 1
                _audit_values(
                    session,
                    pipeline_run=pipeline_run,
                    item_id=str(fetch_id),
                    url=fetch_url,
                    status_code=fetch_status_code,
                    action="failed",
                    details={"error": str(exc)[:2000]},
                )
                session.commit()
                continue
            if outcome == "materialized":
                materialized += 1
            elif outcome == "deduplicated":
                deduplicated += 1
                skipped += 1
            else:
                skipped += 1
            session.commit()

        pipeline_run.status = "completed"
    except Exception as exc:
        pipeline_run.status = "failed"
        pipeline_run.error_log = [
            *list(pipeline_run.error_log or []),
            {"error": str(exc)[:2000], "at": utcnow().isoformat()},
        ]
        raise
    finally:
        pipeline_run = session.get(PipelineRun, pipeline_run.id) or pipeline_run
        pipeline_run.processed_items = materialized
        pipeline_run.skipped_items = skipped
        pipeline_run.failed_items = failed
        pipeline_run.completed_at = utcnow()
        pipeline_run.elapsed_seconds = round(time.monotonic() - start, 3)
        pipeline_run.metrics = {
            **dict(pipeline_run.metrics or {}),
            "candidate_fetches_seen": processed,
            "materialized_documents": materialized,
            "deduplicated_fetches": deduplicated,
        }
        session.add(pipeline_run)
        session.commit()

    return WebCorpusSyncResult(
        pipeline_run_id=pipeline_run.id,
        processed_count=processed,
        materialized_count=materialized,
        deduplicated_count=deduplicated,
        skipped_count=skipped,
        failed_count=failed,
    )


def _candidate_fetches(
    session: Session,
    corpus: WebCorpus,
    config: WebCorpusSyncConfig,
) -> list[WebCrawlFetch]:
    existing = select(WebCorpusDocument.fetch_id).where(WebCorpusDocument.corpus_id == corpus.id)
    statement = (
        select(WebCrawlFetch)
        .where(WebCrawlFetch.corpus_id == corpus.id)
        .where(WebCrawlFetch.status == "success")
        .where(~col(WebCrawlFetch.id).in_(existing))
        .order_by(
            col(WebCrawlFetch.quality_score).desc().nulls_last(),
            col(WebCrawlFetch.extracted_text_chars).desc(),
            col(WebCrawlFetch.fetched_at).asc(),
        )
        .limit(config.limit * config.candidate_multiplier)
    )
    if config.run_id is not None:
        statement = statement.where(WebCrawlFetch.run_id == config.run_id)
    if config.classification_filter.enabled:
        statement = statement.where(
            col(WebCrawlFetch.id).in_(
                matching_classified_fetch_ids(corpus.id, config.classification_filter)
            )
        )
    return list(session.scalars(statement).all())


def _sync_fetch(
    *,
    session: Session,
    storage: ObjectStorageBackend,
    corpus: WebCorpus,
    fetch: WebCrawlFetch,
    pipeline_run: PipelineRun,
    config: WebCorpusSyncConfig,
) -> str:
    page = load_or_extract_page(
        storage=storage,
        corpus=corpus,
        fetch=fetch,
        focus_terms=config.focus_terms,
    )
    if page is None or not page.markdown.strip():
        _record_mapping(
            session,
            corpus=corpus,
            fetch=fetch,
            pipeline_run=pipeline_run,
            status="skipped_no_extract",
            quality_score=fetch.quality_score,
            error_text="No extractable markdown/text content.",
        )
        _audit(session, pipeline_run=pipeline_run, fetch=fetch, action="skipped_no_extract")
        return "skipped"

    if page.quality_score < config.min_quality_score:
        _record_mapping(
            session,
            corpus=corpus,
            fetch=fetch,
            pipeline_run=pipeline_run,
            status="skipped_quality",
            quality_score=page.quality_score,
            error_text=f"Quality score {page.quality_score:.4f} below threshold.",
        )
        _audit(
            session,
            pipeline_run=pipeline_run,
            fetch=fetch,
            action="skipped_quality",
            details={"quality_score": page.quality_score},
        )
        return "skipped"

    existing_document_id = _document_for_content_hash(session, corpus, fetch.content_hash)
    if existing_document_id is not None:
        _record_mapping(
            session,
            corpus=corpus,
            fetch=fetch,
            pipeline_run=pipeline_run,
            status="deduplicated",
            document_id=existing_document_id,
            quality_score=page.quality_score,
        )
        _audit(
            session,
            pipeline_run=pipeline_run,
            fetch=fetch,
            action="deduplicated",
            details={"document_id": str(existing_document_id)},
        )
        return "deduplicated"

    document = create_document_asset(
        session=session,
        storage=storage,
        corpus=corpus,
        fetch=fetch,
        page=page,
        chunk_chars=config.chunk_chars,
    )
    _record_mapping(
        session,
        corpus=corpus,
        fetch=fetch,
        pipeline_run=pipeline_run,
        status="materialized",
        document_id=document.id,
        quality_score=page.quality_score,
    )
    _record_output(session, pipeline_run=pipeline_run, corpus=corpus, document=document)
    record_edge(
        session,
        upstream_kind=AssetKind.WEB_CORPUS,
        upstream_id=corpus.id,
        downstream_kind=AssetKind.DOCUMENT,
        downstream_id=document.id,
        edge_type="produces",
        tenant_id=corpus.tenant_id,
        emitter=EmitterEnvelope(
            run_id=pipeline_run.id,
            tool_name=DOCUMENT_SYNC_PIPELINE_TYPE,
            extra={
                "web_crawl_fetch_id": str(fetch.id),
                "web_crawl_url_id": str(fetch.url_id),
                "quality_score": page.quality_score,
            },
        ),
    )
    publish_web_corpus_document_chunks_materialized(
        session,
        corpus=corpus,
        fetch=fetch,
        document=document,
        pipeline_run=pipeline_run,
    )
    _audit(
        session,
        pipeline_run=pipeline_run,
        fetch=fetch,
        action="materialized",
        details={"document_id": str(document.id), "quality_score": page.quality_score},
    )
    return "materialized"


def _record_mapping(
    session: Session,
    *,
    corpus: WebCorpus,
    fetch: WebCrawlFetch,
    pipeline_run: PipelineRun,
    status: str,
    document_id: uuid.UUID | None = None,
    quality_score: float | None = None,
    error_text: str | None = None,
) -> None:
    row = WebCorpusDocument(
        tenant_id=corpus.tenant_id,
        corpus_id=corpus.id,
        project_id=corpus.project_id,
        fetch_id=fetch.id,
        url_id=fetch.url_id,
        document_id=document_id,
        pipeline_run_id=pipeline_run.id,
        status=status,
        source_url=fetch.final_url or fetch.requested_url,
        content_hash=fetch.content_hash,
        quality_score=quality_score,
        materialized_at=utcnow() if document_id is not None else None,
        error_text=error_text,
        metadata_json={
            "status": status,
            "web_crawl_run_id": str(fetch.run_id),
            "requested_url": fetch.requested_url,
            "final_url": fetch.final_url,
        },
    )
    _add_unique(session, row)


def _record_output(
    session: Session,
    *,
    pipeline_run: PipelineRun,
    corpus: WebCorpus,
    document: Document,
) -> None:
    _add_unique(
        session,
        PipelineRunOutput(
            tenant_id=corpus.tenant_id,
            pipeline_run_id=pipeline_run.id,
            asset_kind=AssetKind.DOCUMENT.value,
            asset_id=document.id,
        ),
    )


def _audit(
    session: Session,
    *,
    pipeline_run: PipelineRun,
    fetch: WebCrawlFetch,
    action: str,
    details: dict[str, Any] | None = None,
) -> None:
    _audit_values(
        session,
        pipeline_run=pipeline_run,
        item_id=str(fetch.id),
        url=fetch.final_url or fetch.requested_url,
        status_code=fetch.status_code,
        action=action,
        details=details,
    )


def _audit_values(
    session: Session,
    *,
    pipeline_run: PipelineRun,
    item_id: str,
    url: str,
    status_code: int | None,
    action: str,
    details: dict[str, Any] | None = None,
) -> None:
    session.add(
        PipelineAuditEntry(
            tenant_id=pipeline_run.tenant_id,
            run_id=pipeline_run.id,
            item_id=item_id,
            action=action,
            details={
                "url": url,
                "status_code": status_code,
                **(details or {}),
            },
            reasoning="web_corpus_sync",
        )
    )


def _document_for_content_hash(
    session: Session,
    corpus: WebCorpus,
    content_hash: str | None,
) -> uuid.UUID | None:
    if not content_hash:
        return None
    return session.scalars(
        select(WebCorpusDocument.document_id)
        .where(WebCorpusDocument.corpus_id == corpus.id)
        .where(WebCorpusDocument.content_hash == content_hash)
        .where(WebCorpusDocument.status == "materialized")
        .where(col(WebCorpusDocument.document_id).is_not(None))
        .limit(1)
    ).first()


def _add_unique(session: Session, row: object) -> bool:
    try:
        with session.begin_nested():
            session.add(row)
    except IntegrityError:
        return False
    return True


__all__ = [
    "DOCUMENT_SYNC_PIPELINE_TYPE",
    "WebCorpusSyncConfig",
    "WebCorpusSyncResult",
    "sync_corpus_documents",
]
