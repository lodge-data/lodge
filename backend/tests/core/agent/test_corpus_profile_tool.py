"""get_corpus_profile: ground-truth corpus statistics.

Pins the contract that motivated the tool: a live agent described 898
knowledge-graph entities as "documents" and invented a corpus breakdown
to justify missing a length target. The profile must report real,
project-scoped counts with entities clearly separated from documents.
"""

from __future__ import annotations

import asyncio
import uuid
from contextlib import contextmanager

import pytest
from sqlmodel import Session

from backend.core.agent.corpus_profile_tool import CorpusProfileTool
from backend.models.access.users import User
from backend.models.documents.documents import Document, DocumentChunk
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable

pytestmark = pytest.mark.unit


def _tool(db_session: Session, project_id: uuid.UUID) -> CorpusProfileTool:
    @contextmanager
    def session_factory():
        yield db_session

    return CorpusProfileTool(session_factory, project_id)


def _seed_document(
    db_session: Session, project: Project, title: str, chunks: list[str]
) -> Document:
    document = Document(
        title=title,
        source_path=f"seed/{title}.txt",
        mime_type="text/plain",
        project_id=project.id,
        processing_status="complete",
        chunk_count=len(chunks),
    )
    db_session.add(document)
    db_session.flush()
    for index, content in enumerate(chunks):
        db_session.add(
            DocumentChunk(
                document_id=document.id,
                chunk_index=index,
                content=content,
                token_count=len(content.split()),
            )
        )
    return document


def test_profile_reports_project_scoped_ground_truth(
    db_session: Session, project: Project, admin_user: User
) -> None:
    _seed_document(db_session, project, "Complaint", ["word " * 300, "more " * 150])
    _seed_document(db_session, project, "Order", ["ruling " * 100])
    for name, etype in (("VW AG", "organization"), ("Judge Breyer", "person")):
        db_session.add(
            Entity(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type=etype,
                canonical_name=name,
            )
        )
    db_session.add(
        DataTable(
            project_id=project.id,
            tenant_id=project.tenant_id,
            display_name="emissions",
            pg_table_name=f"dt_{uuid.uuid4().hex}",
            columns=[{"name": "vin", "type": "TEXT"}],
            row_count=42,
        )
    )
    other = Project(name="Other project", owner_id=admin_user.id)
    db_session.add(other)
    db_session.flush()
    _seed_document(db_session, other, "Foreign doc", ["foreign " * 50])
    archived = _seed_document(db_session, project, "Archived doc", ["old " * 200])
    archived.archived_at = archived.created_at
    db_session.add(archived)
    db_session.commit()

    profile = asyncio.run(_tool(db_session, project.id).execute({}))

    documents = profile["documents"]
    assert documents["total"] == 2
    assert documents["fully_processed"] == 2
    assert documents["chunk_count"] == 3
    assert documents["text_characters"] > 0
    assert documents["by_mime_type"] == {"text/plain": 2}
    assert documents["longest_documents"][0]["title"] == "Complaint"
    assert documents["longest_documents"][0]["text_characters"] > 0
    titles = {entry["title"] for entry in documents["longest_documents"]}
    assert "Archived doc" not in titles and "Foreign doc" not in titles
    assert profile["knowledge_graph_entities"]["total"] == 2
    assert profile["knowledge_graph_entities"]["by_type"] == {
        "organization": 1,
        "person": 1,
    }
    assert profile["data_tables"] == {"total": 1, "total_rows": 42}
    assert profile["document_workspaces"]["total"] == 0


def test_profile_of_empty_project_is_all_zeros(
    db_session: Session, project: Project
) -> None:
    profile = asyncio.run(_tool(db_session, project.id).execute({}))

    assert profile["documents"]["total"] == 0
    assert profile["documents"]["text_characters"] == 0
    assert profile["documents"]["approx_text_pages"] == 0
    assert profile["knowledge_graph_entities"]["total"] == 0
    assert profile["data_tables"] == {"total": 0, "total_rows": 0}
