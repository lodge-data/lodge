"""The ontology types and properties a published app's visitors actually read.

Each public read names the types it reads (``entity_type``, ``relationship_types``
and so on) and often the properties it filters, sorts or projects. One row holds
one (project, kind, type, property) the publication has read, with when it was
first and last read. ``property_name`` is empty for the type itself.

Rows are refreshed at most once per throttle window per process
(``backend.modules.public_apps.type_reads``): a consumer app's every visit
must not become a write. ``last_read_at`` is therefore accurate to that window.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Final

from sqlalchemy import CheckConstraint, Column, DateTime, ForeignKey, Index, String, Text
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, UUIDMixin, utcnow

READ_ENTITY_TYPE: Final = "entity_type"
READ_RELATIONSHIP_TYPE: Final = "relationship_type"
READ_KINDS = (READ_ENTITY_TYPE, READ_RELATIONSHIP_TYPE)
#: Longest type or property name kept: the read routes accept 200-character type names.
READ_NAME_MAX_LENGTH = 200


class PublicAppTypeRead(UUIDMixin, TenantMixin, SQLModel, table=True):
    """One type, or one property of a type, a publication has read."""

    __tablename__ = "public_app_type_reads"
    __branch_main_only__ = True
    __table_args__ = (
        Index(
            "uq_public_app_type_reads_read",
            "publication_id",
            "read_project_id",
            "kind",
            "type_name",
            "property_name",
            unique=True,
        ),
        CheckConstraint(
            "kind IN ('entity_type', 'relationship_type')",
            name="ck_public_app_type_reads_kind",
        ),
    )

    publication_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("public_app_publications.id", ondelete="CASCADE"), nullable=False
        )
    )
    #: The project the read ran against: the publication's own or an approved source.
    read_project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    kind: str = Field(sa_column=Column(Text, nullable=False))
    type_name: str = Field(sa_column=Column(String(READ_NAME_MAX_LENGTH), nullable=False))
    property_name: str = Field(
        default="",
        sa_column=Column(String(READ_NAME_MAX_LENGTH), nullable=False, server_default=""),
    )
    first_read_at: datetime = Field(
        default_factory=utcnow, sa_column=Column(DateTime(timezone=True), nullable=False)
    )
    last_read_at: datetime = Field(
        default_factory=utcnow, sa_column=Column(DateTime(timezone=True), nullable=False)
    )


__all__ = [
    "READ_ENTITY_TYPE",
    "READ_KINDS",
    "READ_NAME_MAX_LENGTH",
    "READ_RELATIONSHIP_TYPE",
    "PublicAppTypeRead",
]
