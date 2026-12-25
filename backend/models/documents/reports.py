"""Per-project narrative reports with structured asset references.

A :class:`Report` is a markdown-bodied document operators attach to a
project — a readable narrative answering "what did we do, what did we
find, and where is the evidence?" ``asset_refs`` is an ordered list of
pointers into the project's own assets (documents, datatables, entities,
etc.), each optionally labeled. Rendering is the frontend's job; the
backend's contract is:

- The body is opaque markdown (size-capped so a runaway paste can't
  balloon the row).
- Asset references are validated at write time: each (kind, id) must
  resolve to an asset that belongs to the same project. Cross-project
  smuggling is rejected — an attacker can't use a report as a handle
  to asset rows outside their project.

The monotonic ``version`` supports optimistic concurrency on update
(clients pass ``if_match_version`` and receive 409 on stale writes).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel, field_validator, model_validator
from sqlalchemy import Column, ForeignKey, Index
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel, Text

from backend.models.assets.kinds import AssetKind
from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin


class AssetRef(BaseModel):
    """A single in-report reference to a project asset.

    ``label`` is an optional caption the author attached to the link
    ("Fig. 2" / "Cited in §3"). It's advisory display text — not a
    unique identifier, not indexed.
    """

    kind: AssetKind
    id: uuid.UUID
    label: Optional[str] = Field(default=None, max_length=256)

    @field_validator("label")
    @classmethod
    def _strip_label(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        trimmed = value.strip()
        return trimmed or None


class Report(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """One narrative report scoped to a project."""

    __tablename__ = "reports"
    __table_args__ = (Index("ix_reports_project_updated", "project_id", "updated_at"),)

    project_id: uuid.UUID = Field(foreign_key="projects.id", index=True)
    project_branch_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("project_branches.id", ondelete="CASCADE"),
            nullable=True,
            index=True,
        ),
    )
    title: str = Field(max_length=512)
    body_markdown: str = Field(default="", sa_column=Column(Text, nullable=False))
    # Validated shape on write is ``list[AssetRef]``. Stored raw so
    # migrations can evolve the schema without breaking hand-curated
    # rows; read-side re-runs AssetRef validators.
    asset_refs: list[dict[str, Any]] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default="[]"),
    )
    version: int = Field(default=1)
    created_by: Optional[uuid.UUID] = Field(default=None, foreign_key="users.id", index=True)
    updated_by: Optional[uuid.UUID] = Field(default=None, foreign_key="users.id", index=True)


# 1 MiB of UTF-8 encoded text. Well past "reasonable report" territory
# (the longest NSF narrative is 15 pages ~75 KiB), small enough that a
# single bad paste from a PDF extractor can't blow up the row. Enforced
# in bytes, not characters, so a caller can't bypass the cap by pasting
# 1 M multi-byte characters (which pydantic's ``max_length`` counts as
# 1 M regardless of encoded size). The DB column itself stays Text — no
# hard-coded cap to migrate later if research teams push the envelope.
MAX_BODY_BYTES = 1_048_576

# 500 asset references on one report is a generous ceiling — a full
# literature review on a mid-size study might cite 100–200 assets. The
# cap exists so an accidental script-generated payload can't push a
# 50_000-element array into the JSONB column and then block every read
# serializing it back.
MAX_ASSET_REFS = 500


def _check_body_size(value: str) -> str:
    if len(value.encode("utf-8")) > MAX_BODY_BYTES:
        raise ValueError(f"body_markdown exceeds {MAX_BODY_BYTES} bytes after UTF-8 encoding")
    return value


class ReportCreate(SQLModel):
    """Request body for ``POST /projects/{project_id}/reports``."""

    title: str = Field(min_length=1, max_length=512)
    body_markdown: str = Field(default="")
    asset_refs: list[AssetRef] = Field(default_factory=list, max_length=MAX_ASSET_REFS)

    @field_validator("title")
    @classmethod
    def _strip_title(cls, value: str) -> str:
        trimmed = value.strip()
        if not trimmed:
            raise ValueError("title must not be empty")
        return trimmed

    @field_validator("body_markdown")
    @classmethod
    def _check_body(cls, value: str) -> str:
        return _check_body_size(value)


class ReportUpdate(SQLModel):
    """Request body for ``PUT /projects/{project_id}/reports/{report_id}``.

    All top-level fields are optional — the client sends only the
    subset they're changing. ``if_match_version`` is optional; when
    provided, the endpoint rejects the write with 409 if the stored
    version has advanced.

    At least one of ``title``, ``body_markdown``, or ``asset_refs``
    must be supplied. A payload with only ``if_match_version`` (or a
    bare ``{}``) is rejected as 422 — a no-op PUT that silently
    bumped ``version`` would poison every other writer's optimistic-
    concurrency check without changing any content.
    """

    title: Optional[str] = Field(default=None, min_length=1, max_length=512)
    body_markdown: Optional[str] = Field(default=None)
    asset_refs: Optional[list[AssetRef]] = Field(default=None, max_length=MAX_ASSET_REFS)
    if_match_version: Optional[int] = None

    @field_validator("title")
    @classmethod
    def _strip_title(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        trimmed = value.strip()
        if not trimmed:
            raise ValueError("title must not be empty")
        return trimmed

    @field_validator("body_markdown")
    @classmethod
    def _check_body(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        return _check_body_size(value)

    @model_validator(mode="after")
    def _at_least_one_content_field(self) -> "ReportUpdate":
        if self.title is None and self.body_markdown is None and self.asset_refs is None:
            raise ValueError("update must supply at least one of: title, body_markdown, asset_refs")
        return self


class ReportRead(SQLModel):
    """Response payload for a single report."""

    model_config = {"from_attributes": True}

    id: uuid.UUID
    project_id: uuid.UUID
    title: str
    body_markdown: str
    asset_refs: list[dict[str, Any]]
    version: int
    created_by: Optional[uuid.UUID]
    updated_by: Optional[uuid.UUID]
    created_at: datetime
    updated_at: datetime


class ReportSummary(SQLModel):
    """Lightweight listing row — omits ``body_markdown`` so list
    responses don't serialize every report's full prose.
    """

    model_config = {"from_attributes": True}

    id: uuid.UUID
    project_id: uuid.UUID
    title: str
    asset_ref_count: int
    version: int
    updated_by: Optional[uuid.UUID]
    created_at: datetime
    updated_at: datetime
