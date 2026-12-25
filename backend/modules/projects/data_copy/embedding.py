"""Embed copied documents once their organization has an embedding model.

A copied document carries its text, pages and chunks but no vectors: vectors
belong to the embedding model that made them, and a new organization embeds
with its own. Until it connects one, a copied document is complete for
reading and citing and waits ``pending_embedding`` for search.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable

from sqlmodel import Session, col, select

from backend.core.ontology.branch_visibility import main_owned_clause
from backend.models.documents.documents import Document
from backend.modules.asset_graph.assets.document_vector_queue import (
    PENDING_EMBEDDING,
    queue_document_vectors,
)
from backend.modules.projects.data_copy.graph import COPY_TRIGGER


def queue_document_embedding(
    session: Session, *, document_ids: Iterable[uuid.UUID], tenant_id: uuid.UUID | None
) -> None:
    """Queue the vectors of each document; the worker picks them up after commit."""
    for document_id in document_ids:
        queue_document_vectors(session, document_id, source=COPY_TRIGGER, tenant_id=tenant_id)


def documents_awaiting_embedding(session: Session, project_id: uuid.UUID) -> list[uuid.UUID]:
    """The project's main-line documents still waiting for vectors."""
    return list(
        session.exec(
            select(Document.id)
            .where(Document.project_id == project_id)
            .where(main_owned_clause(Document))
            .where(Document.processing_status == PENDING_EMBEDDING)
            .order_by(col(Document.created_at), col(Document.id))
        ).all()
    )


__all__ = ["documents_awaiting_embedding", "queue_document_embedding"]
