"""A request to move an account's login email to a new address.

The change happens only when the new address opens the single-use link sent
to it, so only the SHA-256 hash of that link's token is stored. A person has
at most one ``pending`` request; a new one marks the old one ``replaced``.
Finished rows stay, so a link opened twice, after a newer request, or after
cancelling says which of those happened instead of a bare "invalid link".
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import Column, DateTime, ForeignKey, Index, text
from sqlalchemy.dialects.postgresql import UUID
from sqlmodel import Field, SQLModel

from backend.models.base import TimestampMixin, UUIDMixin

#: Waiting for the new address to open its link.
PENDING = "pending"
#: The new address opened the link and the account now signs in with it.
CONFIRMED = "confirmed"
#: The person (or their administrator, by starting a new one) withdrew it.
CANCELLED = "cancelled"
#: A newer request for the same account took its place.
REPLACED = "replaced"


class EmailChangeRequest(UUIDMixin, TimestampMixin, SQLModel, table=True):
    __tablename__ = "email_change_requests"
    __table_args__ = (
        Index(
            "uq_email_change_requests_pending_user",
            "user_id",
            unique=True,
            postgresql_where=text("status = 'pending'"),
        ),
    )

    user_id: uuid.UUID = Field(
        sa_column=Column(
            UUID(as_uuid=True),
            ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    new_email: str = Field(max_length=320)
    token_hash: str = Field(index=True, unique=True, max_length=64)
    status: str = Field(default=PENDING, max_length=16)
    expires_at: datetime = Field(sa_column=Column(DateTime(timezone=True), nullable=False))
    #: Who started it: the account itself, or an administrator of its organization.
    requested_by_user_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            UUID(as_uuid=True),
            ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
            index=True,
        ),
    )
    finished_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )

    @property
    def by_administrator(self) -> bool:
        """Started by someone other than the account, including an administrator since removed."""
        return self.requested_by_user_id != self.user_id


__all__ = ["CANCELLED", "CONFIRMED", "EmailChangeRequest", "PENDING", "REPLACED"]
