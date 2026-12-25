from __future__ import annotations

from types import MappingProxyType

import pytest
from sqlmodel import Session

from backend.models.documents.documents import Document, DocumentChunk
from backend.models.projects.projects import Project
from backend.modules.asset_graph import RunContext
from backend.modules.asset_graph.assets.document_chunks import register_document_chunks_asset
from backend.modules.asset_graph.core.registry import _clear_registry


@pytest.fixture(autouse=True)
def ensure_document_chunks_registered():
    """Other asset-graph tests use ``_clear_registry()`` in their
    own autouse fixtures, which wipes the production
    ``document.chunks`` registration that ran at module import.
    Recover via ``register_document_chunks_asset`` — single source
    of truth for the @asset kwargs, so a description/group tweak
    in production stays in sync without a parallel test edit."""
    _clear_registry()
    register_document_chunks_asset()
    yield
    _clear_registry()


def make_doc(
    db_session: Session,
    project: Project,
    title: str = "probe-doc",
) -> Document:
    doc = Document(
        title=title,
        source_path=f"/probe/{title}",
        mime_type="text/plain",
        project_id=project.id,
        chunk_count=0,
        processing_status="pending",
    )
    db_session.add(doc)
    db_session.commit()
    db_session.refresh(doc)
    return doc


def seed_chunks(
    db_session: Session,
    doc: Document,
    pieces: list[str],
) -> None:
    """Seed DocumentChunk rows in chunk_index order."""
    for i, content in enumerate(pieces):
        db_session.add(
            DocumentChunk(
                document_id=doc.id,
                chunk_index=i,
                content=content,
                token_count=len(content) // 4,
            )
        )
    doc.chunk_count = len(pieces)
    db_session.add(doc)
    db_session.commit()


def make_context(db_session: Session, partition_key: str | None) -> RunContext:
    return RunContext(
        session=db_session,
        upstream=MappingProxyType({}),
        now=__import__("datetime").datetime.now(__import__("datetime").timezone.utc),
        partition_key=partition_key,
    )
