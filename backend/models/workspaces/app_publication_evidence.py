"""The documents a published app may show its visitors as evidence.

A published app reads its project's records as a viewer with no content
access: it sees a value, never the document passage behind it. Its publisher
may release specific documents as *evidence*: their pages, and the quotes cited
from them, then reach every viewer of the app. A release names one document of
the app's project or of an approved source project. It holds only while the
publisher who released it can still read that document's content, the document
is not deleted and its consent stands, and its project may be released
publicly. ``backend.modules.public_apps.evidence_documents`` checks all of that
on every read.
"""

from __future__ import annotations

import uuid
from typing import Optional

from sqlalchemy import CheckConstraint, Column, ForeignKey, Index, text
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin


class PublicationEvidenceDocument(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """One document a publication releases to its viewers as evidence."""

    __tablename__ = "publication_evidence_documents"
    __branch_main_only__ = True
    __table_args__ = (
        # Exactly one app releases each row: a hosted publication or an external app.
        CheckConstraint(
            "num_nonnulls(publication_id, external_app_id) = 1",
            name="ck_publication_evidence_documents_one_app",
        ),
        Index(
            "uq_publication_evidence_documents_publication",
            "publication_id",
            "document_id",
            unique=True,
            postgresql_where=text("publication_id IS NOT NULL"),
        ),
        Index(
            "uq_publication_evidence_documents_external_app",
            "external_app_id",
            "document_id",
            unique=True,
            postgresql_where=text("external_app_id IS NOT NULL"),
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
    document_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    #: The publisher who released it. The release holds only while this person can
    #: still read the document's content.
    added_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
    )


__all__ = ["PublicationEvidenceDocument"]
