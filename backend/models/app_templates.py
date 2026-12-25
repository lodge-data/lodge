"""Per-app store listings, their published versions, screenshots and installs.

Each publish of a listing appends an immutable version holding the source app
and its included definitions. An install records the version it is on and the
app source Lodge last wrote, the common ancestor of a later update's merge.
Unpublishing archives the listing and preserves existing installs. Screenshots
belong to the source app and can be edited before publishing.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal, Optional, get_args

from sqlalchemy import (
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin, utcnow

VISIBILITY_ORGANIZATION = "organization"
VISIBILITY_EVERYONE = "everyone"
VISIBILITIES = (VISIBILITY_ORGANIZATION, VISIBILITY_EVERYONE)
NAME_MAX_LENGTH = 256
#: Store categories a publisher files a template under. The store filters by
#: them; a template without one appears only when no category is selected.
AppTemplateCategory = Literal[
    "sales", "operations", "projects", "service", "people", "finance", "inventory"
]
CATEGORIES: tuple[str, ...] = get_args(AppTemplateCategory)
CATEGORY_MAX_LENGTH = 32


class AppTemplate(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    __tablename__ = "app_templates"
    __table_args__ = (
        UniqueConstraint("project_id", "source_app_id", name="uq_app_template_source"),
        CheckConstraint(
            "visibility IN ('organization','everyone')", name="ck_app_templates_visibility"
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    )
    source_app_id: uuid.UUID
    visibility: str = Field(sa_column=Column(String(16), nullable=False))
    name: str = Field(max_length=NAME_MAX_LENGTH)
    description: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    #: One of ``CATEGORIES``, or NULL when the publisher chose none.
    category: Optional[str] = Field(
        default=None, sa_column=Column(String(CATEGORY_MAX_LENGTH), nullable=True)
    )
    #: The latest published version number (``AppTemplateVersion.version``).
    version: int = Field(sa_column=Column(Integer, nullable=False))
    published_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True),
    )
    published_at: datetime = Field(
        default_factory=utcnow, sa_column=Column(DateTime(timezone=True), nullable=False)
    )
    archived_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )


class AppTemplateVersion(UUIDMixin, TenantMixin, SQLModel, table=True):
    """One publish of a listing. Never changes once written."""

    __tablename__ = "app_template_versions"
    __table_args__ = (
        UniqueConstraint("template_id", "version", name="uq_app_template_version"),
    )

    template_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("app_templates.id", ondelete="CASCADE"), nullable=False, index=True
        )
    )
    #: 1 for the first publish, then one more per republish.
    version: int = Field(sa_column=Column(Integer, nullable=False))
    #: The installable definitions as published (see ``app_templates.content.snapshot``).
    #: Installs and updates read this, never the template project, which installers
    #: cannot read.
    definition: dict[str, Any] = Field(
        default_factory=dict, sa_column=Column(JSONB, nullable=False)
    )
    #: Names of what an install adds besides the app, for the store listing
    #: (see ``app_templates.content.contents``).
    contents: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSONB, nullable=False))
    published_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True),
    )
    published_at: datetime = Field(
        default_factory=utcnow, sa_column=Column(DateTime(timezone=True), nullable=False)
    )


class AppTemplateInstall(UUIDMixin, TenantMixin, SQLModel, table=True):
    __tablename__ = "app_template_installs"

    #: NULL once the template project is deleted; the report keeps what was installed.
    template_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("app_templates.id", ondelete="SET NULL"), nullable=True, index=True
        ),
    )
    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    app_workspace_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("app_workspaces.id", ondelete="SET NULL"), nullable=True, index=True
        ),
    )
    #: The version the install is on: the one it installed, or the last update applied.
    #: NULL once the template project is deleted.
    version_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("app_template_versions.id", ondelete="SET NULL"), nullable=True, index=True
        ),
    )
    #: The installer's socket answers, in the install request's form.
    bindings: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSONB, nullable=False))
    report: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSONB, nullable=False))
    #: The app as Lodge last wrote it (``source_files``, ``source_directories``,
    #: ``dependencies``): the base of the next update's three-way merge.
    base_app: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSONB, nullable=False))
    #: Template definition id -> the id of what the install created for it.
    installed_ids: dict[str, str] = Field(
        default_factory=dict, sa_column=Column(JSONB, nullable=False)
    )
    #: Every applied update's report, oldest first.
    updates: list[dict[str, Any]] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    )
    installed_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True),
    )
    installed_at: datetime = Field(
        default_factory=utcnow, sa_column=Column(DateTime(timezone=True), nullable=False)
    )


class AppTemplateScreenshot(UUIDMixin, TenantMixin, SQLModel, table=True):
    """One image on a template project's store listing. The bytes are in object storage."""

    __tablename__ = "app_template_screenshots"

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    source_app_id: uuid.UUID | None = Field(default=None)
    #: Listing order, lowest first. The first screenshot is the store card's cover.
    position: int = Field(sa_column=Column(Integer, nullable=False))
    object_key: str = Field(sa_column=Column(String(512), nullable=False))
    content_type: str = Field(sa_column=Column(String(32), nullable=False))
    created_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True),
    )
    created_at: datetime = Field(
        default_factory=utcnow, sa_column=Column(DateTime(timezone=True), nullable=False)
    )
