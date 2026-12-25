"""Ontology dispatch bridge for web-corpus materialized assets."""

from __future__ import annotations

from sqlmodel import Session

from backend.models.documents.documents import Document
from backend.models.events.domain_events import DomainEvent
from backend.models.pipelines.pipeline_runs import PipelineRun
from backend.models.web_corpus import WebCorpus, WebCrawlFetch
from backend.modules.asset_graph.core.downstream_policy import DOWNSTREAM_POLICY_PIPELINE_DEFERRED
from backend.modules.assets import AssetKind
from backend.modules.events import build_domain_event, publish_and_persist
from backend.modules.lineage.materialization_contract import build_materialization_event_payload

WEB_CORPUS_DOCUMENT_CHUNKS_SOURCE = "web_corpus_sync"


def publish_web_corpus_document_chunks_materialized(
    session: Session,
    *,
    corpus: WebCorpus,
    fetch: WebCrawlFetch,
    document: Document,
    pipeline_run: PipelineRun,
) -> DomainEvent:
    """Publish the chunk-ready event consumed by document ontology sensors."""

    if document.project_id != corpus.project_id:
        raise ValueError("web-corpus ontology event cannot cross project boundaries")
    if document.tenant_id != corpus.tenant_id:
        raise ValueError("web-corpus ontology event cannot cross tenant boundaries")

    return publish_and_persist(
        session,
        build_domain_event(
            actor_id=None,
            verb="document.chunks.materialized",
            asset_kind=AssetKind.DOCUMENT.value,
            asset_id=document.id,
            project_id=document.project_id,
            tenant_id=document.tenant_id,
            payload=build_materialization_event_payload(
                base={
                    "source": WEB_CORPUS_DOCUMENT_CHUNKS_SOURCE,
                    "chunk_count": document.chunk_count,
                    "web_corpus_id": str(corpus.id),
                    "web_crawl_fetch_id": str(fetch.id),
                    "web_crawl_url_id": str(fetch.url_id),
                    "web_crawl_run_id": str(fetch.run_id),
                    "web_corpus_sync_run_id": str(pipeline_run.id),
                    "source_url": fetch.final_url or fetch.requested_url,
                    "quality_score": fetch.quality_score,
                },
                producer_kind="web_corpus",
                producer_id=pipeline_run.id,
                materialization_role="web_corpus_document_chunks",
                target_asset_kind=AssetKind.DOCUMENT,
                target_asset_id=document.id,
                target_mode="commit_existing",
                source_asset_kind=AssetKind.WEB_CORPUS,
                source_asset_id=corpus.id,
                downstream_policy=DOWNSTREAM_POLICY_PIPELINE_DEFERRED,
                materialization_context={
                    "producer_kind": "web_corpus",
                    "producer_id": pipeline_run.id,
                    "project_id": corpus.project_id,
                },
            ),
        ),
    )


__all__ = [
    "WEB_CORPUS_DOCUMENT_CHUNKS_SOURCE",
    "publish_web_corpus_document_chunks_materialized",
]
