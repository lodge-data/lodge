"""SpreadsheetWorkspace — Univer-backed spreadsheet asset.

Spreadsheet workspaces are the "Excel clone" surface researchers
edit through. They follow the registry contract every other
workspace satisfies (workspaces/__init__.py, asset registry
_ENTRIES, capability registration, state-schema declaration) so
versioning + restore + agent tools fall out for free per the
registry-driven model.

Each workspace optionally binds to a source ``DataTable`` or a
source ``Document`` workbook blob. DataTable-backed workspaces can
materialize back as a new transaction on the bound table via
``create_table_from_dataframe(target_datatable_id=...)``; document-
backed workspaces preserve the source workbook as evidence and keep
edits in workspace state. A "blank" workspace has no source binding.

``state_json`` holds the Univer ``IWorkbookData`` shape verbatim
so the SDK can hydrate the workbook on open with a single
``createUniverSheet(state_json)`` call. Same format Univer's
collab plugin already uses — keeps the realtime path free of
translation layers.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import Column, ForeignKey, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import ArchiveMixin, TenantMixin, TimestampMixin, UUIDMixin


class SpreadsheetWorkspace(
    UUIDMixin, TimestampMixin, TenantMixin, ArchiveMixin, SQLModel, table=True
):
    """A project-scoped Univer spreadsheet."""

    __tablename__ = "spreadsheet_workspaces"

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
    name: str = Field(max_length=512, index=True)
    description: Optional[str] = Field(default=None, sa_column=Column(Text))

    # Origin of the workbook. ``"blank"`` = standalone Univer workbook;
    # ``"datatable"`` = one-sheet workbook bound to a DataTable;
    # ``"document"`` = full workbook imported from a source Document blob.
    data_source_kind: str = Field(
        default="blank",
        max_length=16,
        sa_column_kwargs={"server_default": "blank"},
    )
    data_source_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("data_tables.id", ondelete="SET NULL"),
            nullable=True,
            index=True,
        ),
    )
    source_document_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("documents.id", ondelete="SET NULL"),
            nullable=True,
            index=True,
        ),
    )

    # The bound DataTable's ``live_transaction_id`` that ``state_json`` was
    # seeded from (create, reseed) or last committed as (materialize).
    # Materialize writes the whole sheet back to the table, so it refuses
    # when the table's live transaction has moved past this one (a newer
    # upload, restore, or another writer): committing would silently replace
    # those rows with the sheet's older copy. NULL for blank and
    # document-backed workbooks, and for a table that had no transaction yet.
    seeded_transaction_id: Optional[uuid.UUID] = Field(default=None, nullable=True)

    # Univer workbook state. Verbatim ``IWorkbookData`` JSON the
    # SDK passes to ``createUniverSheet``. PATCH writes this in
    # full; the realtime collab path layers a CRDT on top so
    # concurrent edits merge cleanly. Empty default keeps the
    # create-blank path one-line.
    state_json: dict = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )


# ---------------------------------------------------------------------------
# Pydantic API schemas
# ---------------------------------------------------------------------------


class SpreadsheetWorkspaceCreate(SQLModel):
    project_id: uuid.UUID
    name: str = Field(min_length=1, max_length=512)
    description: Optional[str] = Field(default=None, max_length=4096)
    data_source_kind: str = Field(default="blank")
    data_source_id: Optional[uuid.UUID] = None
    source_document_id: Optional[uuid.UUID] = None


class SpreadsheetWorkspaceUpdate(SQLModel):
    """Metadata + state update. Workbook cell edits land here in
    PATCH-with-full-state form for metadata and non-realtime clients."""

    name: Optional[str] = Field(default=None, min_length=1, max_length=512)
    description: Optional[str] = Field(default=None, max_length=4096)
    state_json: Optional[dict] = None


class SpreadsheetWorkspaceMaterialize(SQLModel):
    """Optional visible workbook snapshot for a stable materialize action."""

    state_json: Optional[dict] = None


class SpreadsheetWorkspaceRead(SQLModel):
    id: uuid.UUID
    project_id: uuid.UUID
    project_branch_id: Optional[uuid.UUID] = None
    name: str
    description: Optional[str] = None
    data_source_kind: str
    data_source_id: Optional[uuid.UUID] = None
    source_document_id: Optional[uuid.UUID] = None
    state_json: dict
    created_at: datetime
    updated_at: datetime
    archived_at: Optional[datetime] = None
