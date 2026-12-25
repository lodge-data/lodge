from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from sqlmodel import Session, select

from backend.models.documents.documents import Document
from backend.models.events.domain_events import DomainEvent
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.web_corpus.config import CrawlConfig
from backend.modules.web_corpus.crawler import WebCrawler
from backend.modules.web_corpus.service import create_corpus
from backend.modules.web_corpus.sync import WebCorpusSyncConfig, sync_corpus_documents
from backend.modules.web_corpus.table_sync import (
    WebCorpusTableSyncConfig,
    sync_corpus_tables,
)

pytestmark = pytest.mark.unit


def test_web_corpus_assets_emit_deferred_ontology_events(
    db_session: Session,
    project: Project,
    tmp_path: Path,
) -> None:
    corpus = create_corpus(db_session, project_id=project.id, name="Ontology bridge web")
    db_session.commit()

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "text/html; charset=utf-8"},
            text="""
                <html>
                  <head><title>Falcons roster</title></head>
                  <body>
                    <main>
                      <h1>Falcons roster</h1>
                      <p>Roster schedule statistics recruiting and eligibility details.</p>
                      <table>
                        <caption>Varsity roster</caption>
                        <thead>
                          <tr><th>Athlete</th><th>Class</th><th>Event</th></tr>
                        </thead>
                        <tbody>
                          <tr><td>Ada Long</td><td>2027</td><td>100m</td></tr>
                          <tr><td>Bo Miles</td><td>2026</td><td>Long Jump</td></tr>
                        </tbody>
                      </table>
                    </main>
                  </body>
                </html>
            """,
        )

    storage = LocalFilesystemBackend(tmp_path)
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        crawl = WebCrawler(
            session=db_session,
            storage=storage,
            client=client,
            config=CrawlConfig(
                max_pages=1,
                respect_robots=False,
                enforce_public_network_targets=False,
                frontier_quality_terms=("roster", "statistics", "recruiting"),
            ),
        ).run(corpus_id=corpus.id, seed_urls=["https://example.test/roster"])

    doc_result = sync_corpus_documents(
        session=db_session,
        storage=storage,
        corpus_id=corpus.id,
        config=WebCorpusSyncConfig(limit=10, min_quality_score=0.1),
    )
    table_result = sync_corpus_tables(
        session=db_session,
        storage=storage,
        corpus_id=corpus.id,
        config=WebCorpusTableSyncConfig(
            limit=10,
            run_id=crawl.run_id,
            min_quality_score=0.1,
            focus_terms=("roster", "statistics", "recruiting"),
        ),
    )

    assert doc_result.materialized_count == 1
    assert table_result.materialized_count == 1

    document = db_session.scalars(select(Document)).one()
    datatable = db_session.scalars(select(DataTable)).one()

    document_event = db_session.scalars(
        select(DomainEvent).where(
            DomainEvent.verb == "document.chunks.materialized",
            DomainEvent.asset_kind == "document",
            DomainEvent.asset_id == document.id,
        )
    ).one()
    assert document_event.project_id == project.id
    assert document_event.tenant_id == corpus.tenant_id
    assert document_event.payload["source"] == "web_corpus_sync"
    assert document_event.payload["producer_kind"] == "web_corpus"
    assert document_event.payload["source_asset_kind"] == "web_corpus"
    assert document_event.payload["source_asset_id"] == str(corpus.id)
    assert document_event.payload["target_asset_kind"] == "document"
    assert document_event.payload["target_asset_id"] == str(document.id)
    assert document_event.payload["downstream_policy"] == "pipeline_deferred"

    table_event = db_session.scalars(
        select(DomainEvent).where(
            DomainEvent.verb == "datatable.materialized",
            DomainEvent.asset_kind == "datatable",
            DomainEvent.asset_id == datatable.id,
        )
    ).one()
    assert table_event.payload["producer_kind"] == "data_table_transaction"
    assert table_event.payload["target_asset_kind"] == "datatable"
    assert table_event.payload["target_asset_id"] == str(datatable.id)
    assert table_event.payload["downstream_policy"] == "pipeline_deferred"
