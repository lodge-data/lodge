"""Document tools hand the agent each chunk's pages, so it can cite ``page``.

A chunk's pages live in its ingestion metadata (``page_number`` or a
``page_numbers`` list). The read ledger already locates each read at a page;
these tests pin that the agent sees the same pages in the tool output.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from sqlmodel import Session

from backend.core.agent.document_search_tools import GetChunkContextTool, SearchDocumentsTool
from backend.core.agent.run_python.document_reads import chunk_page_fields
from backend.models.documents.documents import Document, DocumentChunk
from backend.models.projects.projects import Project

pytestmark = [pytest.mark.unit, pytest.mark.usefixtures("acting_admin")]


def test_chunk_page_fields_reads_every_metadata_shape() -> None:
    assert chunk_page_fields({"page_numbers": [3, 2, 2]}) == {
        "page_number": 2,
        "page_numbers": [2, 3],
    }
    assert chunk_page_fields({"page_number": 4}) == {"page_number": 4, "page_numbers": [4]}
    assert chunk_page_fields({"page_number": 5, "page_numbers": [5, 6]}) == {
        "page_number": 5,
        "page_numbers": [5, 6],
    }
    # Unknown, malformed, or non-page values never become a citable page.
    assert chunk_page_fields(None) == {"page_number": None, "page_numbers": []}
    assert chunk_page_fields({"page_numbers": [0, -1, True, "2"]}) == {
        "page_number": None,
        "page_numbers": [],
    }
    # A non-list ``page_numbers`` used to be iterated: an int raised TypeError
    # out of search_documents, a string yielded its characters.
    for listed in (None, 7, "12", {"1": 1}):
        assert chunk_page_fields({"page_numbers": listed}) == {
            "page_number": None,
            "page_numbers": [],
        }
    assert chunk_page_fields({"page_number": 3, "page_numbers": 7}) == {
        "page_number": 3,
        "page_numbers": [3],
    }


def test_get_chunk_context_returns_each_chunks_pages(
    db_session: Session, session_factory, project: Project
) -> None:
    document = Document(
        title="Supply contract",
        source_path="contracts/supply.pdf",
        mime_type="application/pdf",
        project_id=project.id,
        processing_status="complete",
    )
    db_session.add(document)
    db_session.commit()
    db_session.refresh(document)
    for index, metadata in enumerate(
        [{"page_numbers": [1]}, {"page_numbers": [2, 3]}, {}],
    ):
        db_session.add(
            DocumentChunk(
                document_id=document.id,
                chunk_index=index,
                content=f"chunk {index}",
                token_count=2,
                metadata_json=metadata,
            )
        )
    db_session.commit()

    tool = GetChunkContextTool(session_factory, project.id)
    result = tool._execute_sync({"document_id": str(document.id), "chunk_index": 1, "window": 1})

    assert [
        (chunk["chunk_index"], chunk["page_number"], chunk["page_numbers"])
        for chunk in result["chunks"]
    ] == [(0, 1, [1]), (1, 2, [2, 3]), (2, None, [])]
    description = tool.schema()["description"]
    assert "page_number" in description and "`page`" in description


def test_search_documents_hits_carry_their_pages(
    db_session: Session, session_factory, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Only chunks of documents the agent can open come back.
    monkeypatch.setattr("backend.core.db.session.get_session", session_factory)
    documents = [
        Document(
            title=title,
            source_path=f"documents/{title}",
            mime_type="application/pdf",
            tenant_id=project.tenant_id,
            project_id=project.id,
            processing_status="complete",
        )
        for title in ("a.pdf", "notes.txt")
    ]
    db_session.add_all(documents)
    db_session.commit()
    paged_id, plain_id = (str(document.id) for document in documents)

    class _Embedder:
        def dimension(self) -> int:
            return 3

        async def embed_query(self, _query: str) -> list[float]:
            return [0.1, 0.2, 0.3]

    class _Vectors:
        async def ensure_collection(self, *_args, **_kwargs) -> None:
            return None

        async def search(self, *_args, **_kwargs) -> list[SimpleNamespace]:
            return [
                SimpleNamespace(
                    metadata={
                        "document_id": paged_id,
                        "chunk_index": 7,
                        "filename": "a.pdf",
                        "page_numbers": [9, 8],
                    },
                    score=0.9,
                    content="Delivery within ninety days.",
                ),
                SimpleNamespace(
                    metadata={
                        "document_id": plain_id,
                        "chunk_index": 0,
                        "filename": "notes.txt",
                    },
                    score=0.5,
                    content="No pages here.",
                ),
            ]

    tool = SearchDocumentsTool(_Embedder(), _Vectors(), project.id, tenant_id=project.tenant_id)
    hits = asyncio.run(tool.execute({"query": "delivery"}))["results"]

    assert [(hit["page_number"], hit["page_numbers"]) for hit in hits] == [
        (8, [8, 9]),
        (None, []),
    ]
    assert "page_number" in tool.schema()["description"]
