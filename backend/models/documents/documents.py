import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import Column, ForeignKey, Index, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, Session, SQLModel, Text

from backend.models.base import (
    ArchiveMixin,
    ProjectBranchMixin,
    SoftDeleteMixin,
    TenantMixin,
    TimestampMixin,
    UUIDMixin,
)


class DocumentBase(SQLModel):
    title: str = Field(max_length=1024)
    source_path: str = Field(max_length=2048)
    mime_type: str = Field(max_length=256, default="text/plain")
    project_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=True,
            index=True,
        ),
    )


class Document(
    UUIDMixin,
    TimestampMixin,
    TenantMixin,
    SoftDeleteMixin,
    ArchiveMixin,
    DocumentBase,
    table=True,
):
    __tablename__ = "documents"
    __table_args__ = (
        # Documents waiting for a search model; the pending-embedding sweep
        # reads only these (migration 0867).
        Index(
            "ix_documents_pending_embedding_tenant",
            "tenant_id",
            "updated_at",
            postgresql_where=text(
                "processing_status = 'pending_embedding' "
                "AND deleted_at IS NULL AND project_id IS NOT NULL"
            ),
        ),
    )
    project_branch_id: Optional[uuid.UUID] = Field(
        default=None,
        foreign_key="project_branches.id",
        index=True,
    )
    extra_metadata: Optional[dict] = Field(default=None, sa_column=Column("metadata", JSONB))
    content_hash: Optional[str] = Field(default=None, max_length=128)
    chunk_count: int = Field(default=0)
    processing_status: str = Field(default="pending", max_length=32)
    # Free-form reason captured when processing_status transitions to
    # "failed" or "skipped_permanent". Connector handlers return arbitrary
    # error strings ("file too large (X bytes, limit Y)", "create_table:
    # <exception>", etc.); the unstructured pipeline emits a finite set
    # of err_labels ("no_chunks", "extraction_failed"). Stored verbatim
    # so the admin UI can show the operator what actually went wrong
    # instead of a bare "failed" count.
    processing_error: Optional[str] = Field(default=None, sa_column=Column(Text))
    # text | structured | media -- distinguishes the artifact flavor.
    kind: str = Field(default="text", max_length=32)
    # When this document originated from a connector sync, link back so the
    # connectors hub can show counts and a future purge action can target it.
    connector_config_id: Optional[uuid.UUID] = Field(
        default=None, foreign_key="connector_configs.id", index=True
    )
    # FK to the source document when this row is a de-identified
    # derivative. Populated by the HIPAA de-identification endpoint.
    # ``None`` for original documents. ``ON DELETE SET NULL`` lets
    # the derivative outlive the source — the IRB chain-of-custody
    # is preserved in the audit_log stream and the derivative's
    # own existence is evidence of the transform.
    source_document_id: Optional[uuid.UUID] = Field(
        default=None,
        foreign_key="documents.id",
        index=True,
    )
    # Object-storage key for the document's original bytes.
    # ``None`` for legacy documents whose original bytes were
    # already TTL-evicted from the staging Redis key by the time
    # the migration shipped — those continue to work via the
    # join+rechunk path on document.chunks. New uploads + connector
    # syncs write to the configured object-storage backend and
    # stamp this column; ``document.chunks`` reads from the blob
    # when present so the imperative chunker can retire.
    original_blob_key: Optional[str] = Field(default=None, max_length=512)


class DocumentCreate(SQLModel):
    title: str
    source_path: str
    mime_type: str = "text/plain"
    project_id: Optional[uuid.UUID] = None
    extra_metadata: Optional[dict] = None


class DocumentRead(SQLModel):
    id: uuid.UUID
    title: str
    source_path: str
    mime_type: str
    project_id: Optional[uuid.UUID]
    project_branch_id: Optional[uuid.UUID] = None
    extra_metadata: Optional[dict] = None
    chunk_count: int
    processing_status: str = "pending"
    kind: str = "text"
    connector_config_id: Optional[uuid.UUID] = None
    has_original_blob: bool = False
    deleted_at: Optional[datetime] = None
    archived_at: Optional[datetime] = None


class DocumentChunkBase(SQLModel):
    document_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("documents.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
    )
    chunk_index: int = Field(ge=0)
    content: str = Field(sa_column=Column(Text))
    token_count: int = Field(default=0)
    metadata_json: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )


class DocumentChunk(
    UUIDMixin,
    TimestampMixin,
    TenantMixin,
    ProjectBranchMixin,
    DocumentChunkBase,
    table=True,
):
    __tablename__ = "document_chunks"
    # Embedding vector is managed by PgVectorStore, not SQLModel


class DocumentChunkCreate(SQLModel):
    document_id: uuid.UUID
    chunk_index: int
    content: str
    token_count: int = 0
    metadata_json: dict[str, Any] = Field(default_factory=dict)


class DocumentChunkRead(SQLModel):
    id: uuid.UUID
    document_id: uuid.UUID
    chunk_index: int
    content: str
    token_count: int
    metadata_json: dict[str, Any]


class DocumentElementBase(SQLModel):
    document_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("documents.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
    )
    element_index: int = Field(ge=0)
    element_id: str = Field(max_length=256)
    element_type: str = Field(max_length=128)
    text: str = Field(default="", sa_column=Column(Text, nullable=False))
    text_as_html: Optional[str] = Field(default=None, sa_column=Column(Text))
    parent_element_id: Optional[str] = Field(default=None, max_length=256)
    section_path: list[str] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default="[]"),
    )
    page_number: Optional[int] = Field(default=None, index=True)
    metadata_json: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )


class DocumentElement(
    UUIDMixin,
    TimestampMixin,
    TenantMixin,
    ProjectBranchMixin,
    DocumentElementBase,
    table=True,
):
    __tablename__ = "document_elements"
    __table_args__ = (
        Index("ix_document_elements_document_index", "document_id", "element_index"),
        Index("ix_document_elements_document_type", "document_id", "element_type"),
        Index("ix_document_elements_document_page", "document_id", "page_number"),
    )


class DocumentElementRead(SQLModel):
    id: uuid.UUID
    document_id: uuid.UUID
    element_index: int
    element_id: str
    element_type: str
    text: str
    text_as_html: Optional[str]
    parent_element_id: Optional[str]
    section_path: list[str]
    page_number: Optional[int]
    metadata_json: dict[str, Any]


def document_parent_tenant_id(session: Session, document: Document) -> Optional[uuid.UUID]:
    """Return the canonical tenant for rows derived from ``document``."""
    if document.tenant_id is not None:
        return document.tenant_id
    if document.project_id is None:
        return None

    from backend.models.projects.projects import get_project_tenant_id

    return get_project_tenant_id(session, document.project_id)
