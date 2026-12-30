from __future__ import annotations

import uuid
from pathlib import Path

import httpx
import pytest
from sqlmodel import Session, select

from backend.core.tables.transactions import read_transaction_rows
from backend.models.assets.edges import AssetEdge
from backend.models.documents.documents import Document, DocumentChunk, DocumentElement
from backend.models.pipelines.pipeline_run_outputs import PipelineRunOutput
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.web_corpus import WebCorpusDataTable, WebCorpusDocument, WebCrawlFetch
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.web_corpus.classifier import (
    WebCorpusClassificationConfig,
    classify_loaded_page,
)
from backend.modules.web_corpus.config import CrawlConfig
from backend.modules.web_corpus.crawler import WebCrawler
from backend.modules.web_corpus.document_materializer import LoadedWebPage
from backend.modules.web_corpus.extract import extract_html
from backend.modules.web_corpus.service import create_corpus
from backend.modules.web_corpus.sync import WebCorpusSyncConfig, sync_corpus_documents
from backend.modules.web_corpus.table_asset_materializer import is_materializable_table
from backend.modules.web_corpus.table_sync import (
    WebCorpusTableSyncConfig,
    sync_corpus_tables,
)

pytestmark = pytest.mark.unit


def test_extract_html_removes_boilerplate_but_keeps_discovery_links() -> None:
    page = extract_html(
        b"""
        <html>
          <head><title>Focused page</title></head>
          <body>
            <header>
              <nav>
                <ul>
                  <li><a href="/football">Football</a></li>
                  <li><a href="/baseball">Baseball</a></li>
                </ul>
              </nav>
            </header>
            <main>
              <article>
                <h1>Falcons roster outlook</h1>
                <p>Transfer portal recruiting notes and eligibility updates for coaches.</p>
                <a href="/team/roster">Roster detail</a>
              </article>
            </main>
            <footer>Subscribe to the newsletter</footer>
          </body>
        </html>
        """
    )

    assert "Football" not in page.markdown
    assert "Subscribe to the newsletter" not in page.text
    assert "# Falcons roster outlook" in page.markdown
    assert "Transfer portal recruiting notes" in page.markdown
    assert {link.href for link in page.links} == {"/football", "/baseball", "/team/roster"}


def test_extract_html_reads_the_page_when_a_small_card_is_an_article() -> None:
    people = "".join(f"<li>Rower {n} Hometown Town {n}</li>" for n in range(40))
    ticker = "<article><ul><li>Story</li></ul></article>"

    in_main = extract_html(
        f"<html><body>{ticker}<main>{ticker}<ul>{people}</ul></main></body></html>".encode()
    )
    no_main = extract_html(f"<html><body>{ticker}<ul>{people}</ul></body></html>".encode())

    for page in (in_main, no_main):
        assert "Rower 39 Hometown Town 39" in page.markdown


def test_extract_html_preserves_full_title_when_storage_title_is_bounded() -> None:
    long_title = "A" * 1100
    page = extract_html(
        f"""
        <html>
          <head><title>{long_title}</title></head>
          <body><main><p>Useful text.</p></main></body>
        </html>
        """.encode()
    )

    assert page.title == long_title[:1024]
    assert page.full_title == long_title


def test_extract_html_captures_materializable_tables() -> None:
    page = extract_html(
        b"""
        <html>
          <head><title>Roster</title></head>
          <body>
            <main>
              <h1>Track roster</h1>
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
        """
    )

    assert len(page.tables) == 1
    table = page.tables[0]
    assert table.caption == "Varsity roster"
    assert table.columns == ("Athlete", "Class", "Event")
    assert table.rows == (("Ada Long", "2027", "100m"), ("Bo Miles", "2026", "Long Jump"))


def test_extract_html_uses_header_after_section_row() -> None:
    page = extract_html(
        b"""
        <html>
          <body>
            <main>
              <table>
                <tr><td>Postseason</td><td>Postseason</td><td>Postseason</td></tr>
                <tr><td>DATE</td><td>OPPONENT</td><td>RESULT</td></tr>
                <tr><td>Regional</td><td>Regional</td><td>Regional</td></tr>
                <tr><td>Mar 20</td><td>Kentucky</td><td>W 75-70</td></tr>
              </table>
            </main>
          </body>
        </html>
        """
    )

    assert len(page.tables) == 1
    table = page.tables[0]
    assert table.columns == ("DATE", "OPPONENT", "RESULT")
    assert table.rows == (("Mar 20", "Kentucky", "W 75-70"),)


def test_extract_html_strips_nul_characters() -> None:
    page = extract_html(
        b"""
        <html>
          <head><title>Roster\x00 detail</title></head>
          <body>
            <main>
              <h1>Falcons\x00 roster</h1>
              <p>Transfer\x00 portal notes.</p>
              <table>
                <tr><th>Athlete\x00</th><th>Class</th></tr>
                <tr><td>Ada\x00 Long</td><td>2027</td></tr>
              </table>
            </main>
          </body>
        </html>
        """
    )

    assert "\x00" not in page.text
    assert "\x00" not in page.markdown
    assert "\x00" not in page.tables[0].columns[0]
    assert page.tables[0].rows[0][0] == "Ada Long"


def test_web_corpus_table_gate_rejects_tiny_layout_tables() -> None:
    assert not is_materializable_table(
        {
            "columns": ["Name", "Value"],
            "rows": [["Instagram", "Follow"], ["Twitter", "Follow"]],
        },
        min_rows=2,
        min_columns=2,
    )


def test_web_corpus_table_gate_requires_informative_columns() -> None:
    assert not is_materializable_table(
        {
            "columns": ["Name", "Value", "Info"],
            "rows": [
                ["Ada Long", "2027", "100m"],
                ["Bo Miles", "2026", "Long Jump"],
            ],
        },
        min_rows=2,
        min_columns=2,
    )


def test_web_corpus_table_gate_accepts_dense_sports_tables() -> None:
    assert is_materializable_table(
        {
            "columns": ["Athlete", "Class", "Event"],
            "rows": [
                ["Ada Long", "2027", "100m"],
                ["Bo Miles", "2026", "Long Jump"],
            ],
        },
        min_rows=2,
        min_columns=2,
    )


def test_web_corpus_classifier_uses_campaign_profile_terms() -> None:
    fetch = WebCrawlFetch(
        corpus_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        run_id=uuid.uuid4(),
        url_id=uuid.uuid4(),
        requested_url="https://example.test/observations",
        final_url="https://example.test/observations",
        status_code=200,
        title="Quasar observation table",
        quality_score=0.82,
    )
    page = LoadedWebPage(
        markdown="Quasar observation release with calibrated spectroscopy and source notes.",
        structured={
            "title": "Quasar observation table",
            "tables": [
                {
                    "columns": ["Particle", "Magnitude", "Signal"],
                    "rows": [["A", "10", "0.9"]] * 50,
                    "row_count": 50,
                    "column_count": 3,
                }
            ],
        },
        quality_score=0.82,
    )

    classification = classify_loaded_page(
        fetch=fetch,
        page=page,
        config=WebCorpusClassificationConfig(
            vertical="astronomy",
            focus_terms=("quasar", "spectroscopy"),
            label_terms={"observation_table": ("particle", "magnitude")},
            table_threshold=0.20,
            min_action_relevance=0.08,
        ),
    )

    assert classification.action == "materialize_table"
    assert "astronomy" in classification.labels
    assert "observation_table" in classification.labels


def test_web_corpus_classifier_keeps_sitemap_payload_raw() -> None:
    fetch = WebCrawlFetch(
        corpus_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        run_id=uuid.uuid4(),
        url_id=uuid.uuid4(),
        requested_url="https://example.test/sitemap.xml",
        final_url="https://example.test/sitemap.xml",
        status_code=200,
        content_type="application/xml",
        title="Sitemap",
        quality_score=0.88,
    )
    page = LoadedWebPage(
        markdown=" ".join(
            [
                "https://example.test/sports/high-school/football-roster",
                "https://example.test/sports/college/transfer-portal",
                "athletics recruiting schedule roster stats coach athlete team",
            ]
            * 30
        ),
        structured={
            "title": "Sitemap",
            "tables": [
                {
                    "columns": ["URL", "Last Modified"],
                    "rows": [["https://example.test/team", "2026-05-31"]] * 80,
                    "row_count": 80,
                    "column_count": 2,
                }
            ],
        },
        quality_score=0.88,
    )

    classification = classify_loaded_page(
        fetch=fetch,
        page=page,
        config=WebCorpusClassificationConfig(
            vertical="athletics",
            focus_terms=("athletics", "recruiting", "roster", "schedule"),
            table_threshold=0.20,
            min_action_relevance=0.08,
        ),
    )

    assert classification.action == "store_raw_only"
    assert "discovery_payload" in classification.reasons
    assert classification.features["discovery_payload"] is True


def test_web_corpus_sync_materializes_document_assets(
    db_session: Session,
    project: Project,
    tmp_path: Path,
) -> None:
    corpus = create_corpus(db_session, project_id=project.id, name="Sync sports web")
    db_session.commit()
    paragraph = " ".join(
        [
            "The varsity athletics program publishes roster schedule results statistics",
            "transfer portal recruiting eligibility and team profile details for coaches.",
        ]
        * 20
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "text/html; charset=utf-8"},
            text=f"""
                <html>
                  <head><title>Falcons Athletics</title></head>
                  <body>
                    <h1>Falcons Athletics</h1>
                    <p>{paragraph}</p>
                    <ul><li>Roster depth chart</li><li>Season schedule</li></ul>
                  </body>
                </html>
            """,
        )

    storage = LocalFilesystemBackend(tmp_path)
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        crawler = WebCrawler(
            session=db_session,
            storage=storage,
            client=client,
            config=CrawlConfig(
                max_pages=1,
                respect_robots=False,
                enforce_public_network_targets=False,
                frontier_quality_terms=("athletics", "roster", "schedule"),
            ),
        )
        crawler.run(corpus_id=corpus.id, seed_urls=["https://example.test/team"])

    result = sync_corpus_documents(
        session=db_session,
        storage=storage,
        corpus_id=corpus.id,
        config=WebCorpusSyncConfig(
            limit=10,
            min_quality_score=0.1,
            focus_terms=("athletics", "roster", "schedule"),
        ),
    )

    assert result.materialized_count == 1
    mapping = db_session.scalars(
        select(WebCorpusDocument).where(WebCorpusDocument.corpus_id == corpus.id)
    ).one()
    assert mapping.status == "materialized"
    assert mapping.document_id is not None

    document = db_session.get(Document, mapping.document_id)
    assert document is not None
    assert document.title == "Falcons Athletics"
    assert document.original_blob_key is not None
    assert storage.exists(document.original_blob_key)
    assert document.extra_metadata["source"] == "web_corpus"
    assert document.chunk_count >= 1

    chunks = db_session.scalars(
        select(DocumentChunk).where(DocumentChunk.document_id == document.id)
    ).all()
    assert chunks
    assert "transfer portal" in chunks[0].content

    elements = db_session.scalars(
        select(DocumentElement).where(DocumentElement.document_id == document.id)
    ).all()
    assert {element.element_type for element in elements} >= {"Title", "NarrativeText"}

    output = db_session.scalars(
        select(PipelineRunOutput).where(PipelineRunOutput.asset_id == document.id)
    ).one()
    assert output.asset_kind == "document"
    assert output.asset_id == document.id

    edge = db_session.scalars(
        select(AssetEdge).where(
            AssetEdge.upstream_id == corpus.id,
            AssetEdge.downstream_id == document.id,
        )
    ).one()
    assert edge.upstream_kind == "web_corpus"
    assert edge.upstream_id == corpus.id
    assert edge.downstream_kind == "document"
    assert edge.downstream_id == document.id
    assert edge.edge_type == "produces"


def test_web_corpus_table_sync_materializes_datatable_assets(
    db_session: Session,
    project: Project,
    tmp_path: Path,
) -> None:
    corpus = create_corpus(db_session, project_id=project.id, name="Table sports web")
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
                        <p>Roster schedule statistics recruiting and eligibility\x00 details.</p>
                      <table>
                        <caption>Varsity roster</caption>
                        <thead>
                          <tr><th>Athlete</th><th>Class</th><th>Event</th></tr>
                        </thead>
                        <tbody>
                          <tr><td>Ada\x00 Long</td><td>2027</td><td>100m</td></tr>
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
        crawler = WebCrawler(
            session=db_session,
            storage=storage,
            client=client,
            config=CrawlConfig(
                max_pages=1,
                respect_robots=False,
                enforce_public_network_targets=False,
                frontier_quality_terms=("roster", "statistics", "recruiting"),
            ),
        )
        crawl = crawler.run(corpus_id=corpus.id, seed_urls=["https://example.test/roster"])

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
    mapping = db_session.scalars(
        select(WebCorpusDataTable).where(WebCorpusDataTable.corpus_id == corpus.id)
    ).one()
    assert mapping.status == "materialized"
    assert mapping.row_count == 2
    assert mapping.column_count == 3
    assert mapping.document_id is not None

    datatable = db_session.get(DataTable, mapping.datatable_id)
    assert datatable is not None
    assert datatable.row_count == 2
    assert {column["name"] for column in datatable.columns} >= {
        "athlete",
        "class",
        "event",
        "source_url",
        "source_row_index",
    }
    assert datatable.live_transaction_id is not None
    frame = read_transaction_rows(db_session, datatable.live_transaction_id)
    assert frame["athlete"].tolist() == ["Ada Long", "Bo Miles"]
    assert frame["source_url"].tolist() == [
        "https://example.test/roster",
        "https://example.test/roster",
    ]

    table_output = db_session.scalars(
        select(PipelineRunOutput).where(
            PipelineRunOutput.asset_kind == "datatable",
            PipelineRunOutput.asset_id == datatable.id,
        )
    ).one()
    assert table_output.asset_id == datatable.id

    edges = db_session.scalars(
        select(AssetEdge).where(AssetEdge.downstream_id == datatable.id)
    ).all()
    assert any(
        edge.upstream_kind == "web_corpus"
        and edge.upstream_id == corpus.id
        and edge.downstream_kind == "datatable"
        and edge.downstream_id == datatable.id
        and edge.edge_type == "produces"
        for edge in edges
    )
    assert any(
        edge.upstream_kind == "document"
        and edge.downstream_kind == "datatable"
        and edge.downstream_id == datatable.id
        and edge.edge_type == "derived_from"
        for edge in edges
    )


def test_web_corpus_table_sync_repairs_document_link_after_document_sync(
    db_session: Session,
    project: Project,
    tmp_path: Path,
) -> None:
    corpus = create_corpus(db_session, project_id=project.id, name="Late document link")
    db_session.commit()

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "text/html; charset=utf-8"},
            text="""
                <html>
                  <head><title>Falcons depth chart</title></head>
                  <body>
                    <main>
                      <h1>Falcons depth chart</h1>
                      <p>Roster schedule statistics recruiting and eligibility notes.</p>
                      <table>
                        <caption>Depth chart</caption>
                        <thead>
                          <tr><th>Player</th><th>Position</th><th>Class</th></tr>
                        </thead>
                        <tbody>
                          <tr><td>Ada Long</td><td>Guard</td><td>Senior</td></tr>
                          <tr><td>Bo Miles</td><td>Forward</td><td>Junior</td></tr>
                        </tbody>
                      </table>
                    </main>
                  </body>
                </html>
            """,
        )

    storage = LocalFilesystemBackend(tmp_path)
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        crawler = WebCrawler(
            session=db_session,
            storage=storage,
            client=client,
            config=CrawlConfig(
                max_pages=1,
                respect_robots=False,
                enforce_public_network_targets=False,
                frontier_quality_terms=("roster", "statistics", "recruiting"),
            ),
        )
        crawl = crawler.run(corpus_id=corpus.id, seed_urls=["https://example.test/depth"])

    first_table_result = sync_corpus_tables(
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

    assert first_table_result.materialized_count == 1
    mapping = db_session.scalars(
        select(WebCorpusDataTable).where(WebCorpusDataTable.corpus_id == corpus.id)
    ).one()
    assert mapping.document_id is None
    datatable = db_session.get(DataTable, mapping.datatable_id)
    assert datatable is not None
    assert datatable.document_id is None

    doc_result = sync_corpus_documents(
        session=db_session,
        storage=storage,
        corpus_id=corpus.id,
        config=WebCorpusSyncConfig(limit=10, min_quality_score=0.1),
    )
    assert doc_result.materialized_count == 1

    second_table_result = sync_corpus_tables(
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

    db_session.refresh(mapping)
    db_session.refresh(datatable)
    assert second_table_result.materialized_count == 0
    assert second_table_result.skipped_count == 1
    assert mapping.document_id is not None
    assert datatable.document_id == mapping.document_id

    edges = db_session.scalars(
        select(AssetEdge).where(AssetEdge.downstream_id == datatable.id)
    ).all()
    assert any(
        edge.upstream_kind == "document"
        and edge.upstream_id == mapping.document_id
        and edge.downstream_kind == "datatable"
        and edge.downstream_id == datatable.id
        and edge.edge_type == "derived_from"
        for edge in edges
    )
