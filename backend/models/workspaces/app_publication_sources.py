"""The projects a published app reads beyond its own, and whether each one agreed.

A published app (a hosted publication, or an external ``lapp_`` registration)
reads the project it was published from. It may also declare
*source projects*: other projects of the same tenant whose records the app
shows. A declaration is a request. The source project's own managers approve
it, and the publisher must still be able to read the source. Until both hold the
source is unreadable to every viewer of the app, in the application and in
Postgres (``lodge_viewer_source_projects`` in the project-read policy).

A row is ``pending`` when declared, ``approved`` by someone who manages the
source project's members, and ``revoked`` when they take that back. A revoked
source stays revoked until the publisher declares it again, which makes it
pending: a decision of the source project is never reversed by the app.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import CheckConstraint, Column, DateTime, ForeignKey, Index, Text, text
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin

SOURCE_PENDING = "pending"
SOURCE_APPROVED = "approved"
SOURCE_REVOKED = "revoked"
SOURCE_STATUSES = (SOURCE_PENDING, SOURCE_APPROVED, SOURCE_REVOKED)


class PublicationSourceProject(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """One source project a publication asked to read."""

    __tablename__ = "publication_source_projects"
    __branch_main_only__ = True
    __table_args__ = (
        # Exactly one app declares each row: a hosted publication or an external app.
        CheckConstraint(
            "num_nonnulls(publication_id, external_app_id) = 1",
            name="ck_publication_source_projects_one_app",
        ),
        Index(
            "uq_publication_source_projects_publication",
            "publication_id",
            "source_project_id",
            unique=True,
            postgresql_where=text("publication_id IS NOT NULL"),
        ),
        Index(
            "uq_publication_source_projects_external_app",
            "external_app_id",
            "source_project_id",
            unique=True,
            postgresql_where=text("external_app_id IS NOT NULL"),
        ),
        Index("ix_publication_source_projects_source", "source_project_id", "status"),
        CheckConstraint(
            "status IN ('pending', 'approved', 'revoked')",
            name="ck_publication_source_projects_status",
        ),
        CheckConstraint(
            "(status = 'approved') = (approved_at IS NOT NULL)",
            name="ck_publication_source_projects_approved_at",
        ),
        CheckConstraint(
            "(status = 'revoked') = (revoked_at IS NOT NULL)",
            name="ck_publication_source_projects_revoked_at",
        ),
    )

    publication_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("public_app_publications.id", ondelete="CASCADE"),
            nullable=True,
            index=True,
        ),
    )
    external_app_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("external_apps.id", ondelete="CASCADE"), nullable=True, index=True
        ),
    )
    source_project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    )
    status: str = Field(
        default=SOURCE_PENDING,
        sa_column=Column(Text, nullable=False, server_default=SOURCE_PENDING),
    )
    #: The publisher or registrant who declared it. The source is readable only while this
    #: person can still read the source project.
    added_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
    )
    approved_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
    )
    approved_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    revoked_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
    )
    revoked_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )


__all__ = [
    "SOURCE_APPROVED",
    "SOURCE_PENDING",
    "SOURCE_REVOKED",
    "SOURCE_STATUSES",
    "PublicationSourceProject",
]
