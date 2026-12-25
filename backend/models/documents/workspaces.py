"""Editable document workspaces.

Corpus ``Document`` rows represent ingested/source material. A
``DocumentWorkspace`` is the mutable collaborative derivative: it can
be seeded from a source document, edited by humans or agents, and
checkpointed into ``asset_versions`` without silently rewriting the
source corpus artifact.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal, Optional

from sqlalchemy import BigInteger, Column, ForeignKey, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import ArchiveMixin, TenantMixin, TimestampMixin, UUIDMixin

DocumentWorkspaceFormat = Literal[
    "blocknote_json",
    "tiptap_json",
    "markdown",
    "plain_text",
    # Added in iter 12: workspaces created post-cutover seed a docx
    # blob and carry ``content_format="docx"`` so the frontend renders
    # through Collabora. Legacy values remain valid for unmigrated rows
    # (one release cycle of kill-switch tolerance).
    "docx",
]

# File format of the workspace's docx blob (added in migration 0185).
# "docx" is the only supported value today; "odt" is reserved for a
# future ODF-native flow. Distinct from ``content_format`` above, which
# describes the legacy in-DB content shape and is being phased out by
# the LibreOffice cutover.
DocumentWorkspaceBlobFormat = Literal["docx", "odt"]


class DocumentWorkspace(
    UUIDMixin,
    TimestampMixin,
    TenantMixin,
    ArchiveMixin,
    SQLModel,
    table=True,
):
    __tablename__ = "document_workspaces"

    project_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
    )
    project_branch_id: Optional[uuid.UUID] = Field(
        default=None,
        foreign_key="project_branches.id",
        index=True,
    )
    name: str = Field(max_length=512)
    description: Optional[str] = Field(default=None, sa_column=Column(Text))
    source_document_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("documents.id", ondelete="SET NULL"),
            nullable=True,
            index=True,
        ),
    )
    source_document_version_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("asset_versions.id", ondelete="SET NULL"),
            nullable=True,
            index=True,
        ),
    )
    content_format: str = Field(default="blocknote_json", max_length=32)
    materialized_text: str = Field(default="", sa_column=Column(Text, nullable=False))
    # Legacy BlockNote document JSON, preserved post-cutover (migration
    # 0187) as kill-switch data. Nothing writes to it anymore — the docx
    # blob is the source of truth, ``materialized_text`` is the indexer
    # cache. Restore copies the value forward from pre-cutover snapshots
    # for fidelity; new code should not read this field.
    legacy_blocknote_json: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    # SHA-256 hex of the current materialized_text cache. Reextract
    # workers update this when docx/plaintext extraction changes.
    materialized_text_hash: Optional[str] = Field(
        default=None,
        max_length=64,
    )
    # SHA-256 hex of the materialized_text version last embedded into
    # the workspace vector collection. NULL means never indexed or stale.
    materialized_text_indexed_hash: Optional[str] = Field(
        default=None,
        max_length=64,
    )
    settings_json: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    # Object-storage key for the workspace's current docx blob. NULL on
    # workspaces that were created in the BlockNote era and haven't
    # been migrated yet; WOPI endpoints return 404 for these.
    blob_key: Optional[str] = Field(default=None, max_length=1024)
    # Opaque version string used as ``X-WOPI-ItemVersion`` for the
    # WOPI optimistic-concurrency contract. Minted as the
    # ``asset_versions.id`` of the version that produced the current
    # blob — stable across reads, changes on every PutFile.
    blob_etag: Optional[str] = Field(default=None, max_length=64)
    # File format of the blob ("docx" / "odt"). NULL when blob_key is
    # NULL (no blob yet); always set when blob_key is.
    format: Optional[str] = Field(default=None, max_length=16)
    size_bytes: Optional[int] = Field(
        default=None,
        sa_column=Column(BigInteger, nullable=True),
    )
    created_by: Optional[uuid.UUID] = Field(default=None, foreign_key="users.id", index=True)


class DocumentWorkspaceCreate(SQLModel):
    source_document_id: Optional[uuid.UUID] = None
    name: Optional[str] = Field(default=None, min_length=1, max_length=512)
    description: Optional[str] = Field(default=None, max_length=4096)
    content_format: DocumentWorkspaceFormat = "blocknote_json"
    materialized_text: Optional[str] = Field(default=None, max_length=2_000_000)
    # legacy_blocknote_json is read-only post-cutover. Request bodies
    # carrying this field are tolerated for backward-compatibility with
    # any caller still seeding from a pre-cutover payload shape, but new
    # callers should omit it; the docx blob is the source of truth.
    legacy_blocknote_json: Optional[dict[str, Any]] = None
    settings_json: Optional[dict[str, Any]] = None


class DocumentWorkspaceUpdate(SQLModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=512)
    description: Optional[str] = Field(default=None, max_length=4096)
    materialized_text: Optional[str] = Field(default=None, max_length=2_000_000)
    settings_json: Optional[dict[str, Any]] = None


class DocumentWorkspaceRead(SQLModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    project_id: uuid.UUID
    project_branch_id: Optional[uuid.UUID] = None
    name: str
    description: Optional[str]
    source_document_id: Optional[uuid.UUID]
    source_document_version_id: Optional[uuid.UUID]
    content_format: DocumentWorkspaceFormat
    materialized_text: str
    legacy_blocknote_json: dict[str, Any]
    settings_json: dict[str, Any]
    blob_key: Optional[str] = None
    blob_etag: Optional[str] = None
    format: Optional[str] = None
    size_bytes: Optional[int] = None
    created_by: Optional[uuid.UUID]
    created_at: datetime
    updated_at: datetime
    archived_at: Optional[datetime]
