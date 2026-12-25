"""Bounded materialization of extracted web tables into Lodge DataTables."""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field

from sqlmodel import Session, col, select

from backend.models.pipelines.pipeline_runs import PipelineRun
from backend.models.web_corpus import (
    WebCorpus,
    WebCrawlFetch,
)
from backend.modules.object_storage.base import ObjectStorageBackend
from backend.modules.web_corpus.classification_filter import (
    ClassificationFetchFilter,
    matching_classified_fetch_ids,
)
from backend.modules.web_corpus.document_materializer import load_or_extract_page
from backend.modules.web_corpus.table_asset_materializer import (
    TABLE_SYNC_PIPELINE_TYPE,
    audit_table_sync,
    is_materializable_table,
    sync_table_payload,
    table_payloads,
    utcnow,
)


@dataclass(frozen=True)
class WebCorpusTableSyncConfig:
    limit: int = 1_000
    min_quality_score: float = 0.5
    run_id: uuid.UUID | None = None
    focus_terms: tuple[str, ...] = ()
    min_rows: int = 2
    min_columns: int = 2
    max_tables_per_fetch: int = 20
    candidate_multiplier: int = 5
    refresh_extraction: bool = True
    classification_filter: ClassificationFetchFilter = field(
        default_factory=ClassificationFetchFilter
    )

    def normalized(self) -> "WebCorpusTableSyncConfig":
        if self.limit < 1:
            raise ValueError("limit must be >= 1")
        if not 0 <= self.min_quality_score <= 1:
            raise ValueError("min_quality_score must be between 0 and 1")
        if self.min_rows < 1:
            raise ValueError("min_rows must be >= 1")
        if self.min_columns < 1:
            raise ValueError("min_columns must be >= 1")
        if self.max_tables_per_fetch < 1:
            raise ValueError("max_tables_per_fetch must be >= 1")
        if self.candidate_multiplier < 1:
            raise ValueError("candidate_multiplier must be >= 1")
        focus_terms = tuple(
            sorted({" ".join(term.lower().split()) for term in self.focus_terms if term.strip()})
        )
        return WebCorpusTableSyncConfig(
            limit=self.limit,
            min_quality_score=self.min_quality_score,
            run_id=self.run_id,
            focus_terms=focus_terms,
            min_rows=self.min_rows,
            min_columns=self.min_columns,
            max_tables_per_fetch=self.max_tables_per_fetch,
            candidate_multiplier=self.candidate_multiplier,
            refresh_extraction=self.refresh_extraction,
            classification_filter=self.classification_filter.normalized(),
        )


@dataclass(frozen=True)
class WebCorpusTableSyncResult:
    pipeline_run_id: uuid.UUID
    processed_fetch_count: int
    processed_table_count: int
    materialized_count: int
    deduplicated_count: int
    skipped_count: int
    failed_count: int


def sync_corpus_tables(
    *,
    session: Session,
    storage: ObjectStorageBackend,
    corpus_id: uuid.UUID,
    config: WebCorpusTableSyncConfig | None = None,
) -> WebCorpusTableSyncResult:
    """Materialize extracted HTML tables from a corpus into DataTable assets."""

    sync_config = (config or WebCorpusTableSyncConfig()).normalized()
    corpus = session.get(WebCorpus, corpus_id)
    if corpus is None:
        raise ValueError(f"web corpus {corpus_id} does not exist")
    if corpus.archived_at is not None:
        raise ValueError(f"web corpus {corpus_id} is archived")

    started = time.monotonic()
    pipeline_run = PipelineRun(
        tenant_id=corpus.tenant_id,
        project_id=corpus.project_id,
        pipeline_type=TABLE_SYNC_PIPELINE_TYPE,
        status="running",
        total_items=sync_config.limit,
        started_at=utcnow(),
        metrics={
            "corpus_id": str(corpus.id),
            "min_quality_score": sync_config.min_quality_score,
            "min_rows": sync_config.min_rows,
            "min_columns": sync_config.min_columns,
        },
    )
    session.add(pipeline_run)
    session.commit()
    session.refresh(pipeline_run)

    materialized = 0
    deduplicated = 0
    skipped = 0
    failed = 0
    processed_fetches = 0
    processed_tables = 0

    for fetch in _candidate_fetches(session, corpus, sync_config):
        if materialized + deduplicated >= sync_config.limit:
            break
        processed_fetches += 1
        try:
            page = load_or_extract_page(
                storage=storage,
                corpus=corpus,
                fetch=fetch,
                focus_terms=sync_config.focus_terms,
                force_refresh=sync_config.refresh_extraction,
            )
        except Exception as exc:
            failed += 1
            audit_table_sync(
                session,
                pipeline_run=pipeline_run,
                fetch=fetch,
                action="failed_fetch_extract",
                details={"error": str(exc)[:2000]},
            )
            session.commit()
            continue
        if page is None:
            skipped += 1
            continue
        if page.quality_score < sync_config.min_quality_score:
            skipped += 1
            continue

        tables = table_payloads(page.structured)[: sync_config.max_tables_per_fetch]
        for table in tables:
            if materialized + deduplicated >= sync_config.limit:
                break
            processed_tables += 1
            if not is_materializable_table(
                table,
                min_rows=sync_config.min_rows,
                min_columns=sync_config.min_columns,
            ):
                skipped += 1
                continue
            try:
                outcome = sync_table_payload(
                    session=session,
                    corpus=corpus,
                    fetch=fetch,
                    pipeline_run=pipeline_run,
                    table=table,
                    quality_score=page.quality_score,
                )
            except Exception as exc:
                failed += 1
                audit_table_sync(
                    session,
                    pipeline_run=pipeline_run,
                    fetch=fetch,
                    action="failed_table_sync",
                    details={
                        "table_index": table.get("table_index"),
                        "error": str(exc)[:2000],
                    },
                )
                session.commit()
                continue
            if outcome == "materialized":
                materialized += 1
            elif outcome == "deduplicated":
                deduplicated += 1
            else:
                skipped += 1

    pipeline_run = session.get(PipelineRun, pipeline_run.id) or pipeline_run
    pipeline_run.status = "completed"
    pipeline_run.processed_items = materialized + deduplicated
    pipeline_run.skipped_items = skipped
    pipeline_run.failed_items = failed
    pipeline_run.completed_at = utcnow()
    pipeline_run.elapsed_seconds = round(time.monotonic() - started, 3)
    pipeline_run.metrics = {
        **dict(pipeline_run.metrics or {}),
        "candidate_fetches_seen": processed_fetches,
        "tables_seen": processed_tables,
        "materialized_datatables": materialized,
        "deduplicated_datatables": deduplicated,
    }
    session.add(pipeline_run)
    session.commit()

    return WebCorpusTableSyncResult(
        pipeline_run_id=pipeline_run.id,
        processed_fetch_count=processed_fetches,
        processed_table_count=processed_tables,
        materialized_count=materialized,
        deduplicated_count=deduplicated,
        skipped_count=skipped,
        failed_count=failed,
    )


def _candidate_fetches(
    session: Session,
    corpus: WebCorpus,
    config: WebCorpusTableSyncConfig,
) -> list[WebCrawlFetch]:
    statement = (
        select(WebCrawlFetch)
        .where(WebCrawlFetch.corpus_id == corpus.id)
        .where(WebCrawlFetch.status == "success")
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


__all__ = [
    "TABLE_SYNC_PIPELINE_TYPE",
    "WebCorpusTableSyncConfig",
    "WebCorpusTableSyncResult",
    "sync_corpus_tables",
]
