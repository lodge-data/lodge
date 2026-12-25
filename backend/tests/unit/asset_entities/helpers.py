from __future__ import annotations

import uuid
from datetime import datetime, timezone
from types import MappingProxyType
from typing import Any, Callable

from sqlmodel import Session, select

from backend.models.documents.documents import Document, DocumentChunk
from backend.models.knowledge.ontology_projection_policies import OntologyProjectionPolicy
from backend.models.projects.projects import Project
from backend.modules.asset_graph import RunContext


class CapturingResolver:
    def __init__(self, return_value: dict | None = None) -> None:
        self.return_value = return_value or {
            "created": 0,
            "merged": 0,
            "relationships": 0,
            "failed_batches": [],
        }
        self.calls: list[dict[str, Any]] = []

    async def __call__(
        self,
        *,
        project_id: uuid.UUID,
        chunks: list[dict],
        session_factory: Callable[[], Any],
        on_progress: Callable[[int, int, int], None] | None = None,
        allowed_entity_types: tuple[str, ...] = (),
        allowed_relationship_types: tuple[str, ...] = (),
        project_relationships: bool = True,
        resume_key: str | None = None,
        should_cancel: Callable[[], bool] | None = None,
        max_chunk_tokens: int | None = None,
        projection_envelope: Any = None,
        extraction_review_mode: str = "off",
    ) -> dict:
        self.calls.append(
            {
                "project_id": project_id,
                "chunks": chunks,
                "session_factory": session_factory,
                "allowed_entity_types": allowed_entity_types,
                "allowed_relationship_types": allowed_relationship_types,
                "project_relationships": project_relationships,
                "resume_key": resume_key,
                "should_cancel": should_cancel,
                "max_chunk_tokens": max_chunk_tokens,
                "projection_envelope": projection_envelope,
                "extraction_review_mode": extraction_review_mode,
            }
        )
        if on_progress is not None:
            on_progress(len(chunks), len(chunks), 7)
        return self.return_value


class CtxYielder:
    def __init__(self, sess: Session) -> None:
        self._sess = sess

    def __enter__(self) -> Session:
        return self._sess

    def __exit__(self, *args, **kwargs) -> None:
        return None


def make_doc(
    db_session: Session,
    project: Project,
    title: str = "ent-probe",
) -> Document:
    doc = Document(
        title=title,
        source_path=f"/probe/{title}",
        mime_type="text/plain",
        project_id=project.id,
        chunk_count=0,
        processing_status="complete",
    )
    db_session.add(doc)
    from backend.tests.support.ontology_extraction_contracts import configure_document_extraction

    configure_document_extraction(db_session, doc)
    db_session.commit()
    db_session.refresh(doc)
    return doc


def seed_chunks(
    db_session: Session,
    doc: Document,
    pieces: list[str],
) -> list[DocumentChunk]:
    chunks: list[DocumentChunk] = []
    for i, content in enumerate(pieces):
        chunk = DocumentChunk(
            document_id=doc.id,
            chunk_index=i,
            content=content,
            token_count=max(1, len(content) // 4),
        )
        db_session.add(chunk)
        chunks.append(chunk)
    doc.chunk_count = len(pieces)
    db_session.add(doc)
    db_session.commit()
    for chunk in chunks:
        db_session.refresh(chunk)
    return chunks


def make_context(
    db_session: Session,
    partition_key: str | None,
    *,
    metadata: dict[str, Any] | None = None,
) -> RunContext:
    return RunContext(
        session=db_session,
        upstream=MappingProxyType({}),
        now=datetime.now(timezone.utc),
        partition_key=partition_key,
        metadata=MappingProxyType(dict(metadata or {})),
    )


def _add_contract_mode_policy(db_session: Session, project: Project, mode: str) -> None:
    """Add a tenanted document-entities projection policy pinned to ``mode``."""
    for row in db_session.exec(
        select(OntologyProjectionPolicy).where(
            OntologyProjectionPolicy.project_id == project.id,
            OntologyProjectionPolicy.source_asset_kind == "document",
            OntologyProjectionPolicy.target_asset_key == "entities",
        )
    ).all():
        db_session.delete(row)
    db_session.flush()
    db_session.add(
        OntologyProjectionPolicy(
            tenant_id=project.tenant_id,
            project_id=project.id,
            source_asset_kind="document",
            source_asset_id=None,
            target_asset_key="entities",
            mode="immediate",
            metadata_json={
                "ontology_contract_mode": mode,
                "entity_type_scope": "unbounded",
                "relationship_type_scope": "unbounded",
            },
        )
    )
    db_session.commit()


def _set_document_contract_mode(db_session: Session, project: Project, doc, mode: str) -> None:
    """Pin the document-entities projection policy to a contract mode so the
    dispatch derives ``project_relationships`` from it."""
    doc.tenant_id = project.tenant_id
    db_session.add(doc)
    _add_contract_mode_policy(db_session, project, mode)
