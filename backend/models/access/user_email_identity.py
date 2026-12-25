"""Per-user outbound email account.

One row stores a user's preferred provider and public sender fields. Resend
keeps its API key in an encrypted credential bundle (the API only exposes its
presence). Gmail keeps no secret here at all: it points at one of the user's
own Gmail connector logins, whose OAuth grant (with the ``gmail.send`` action)
is the credential.
"""

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import Column, DateTime, ForeignKey, Text, UniqueConstraint
from sqlmodel import Field, SQLModel

from backend.models.base import TimestampMixin, UUIDMixin


class UserEmailIdentity(UUIDMixin, TimestampMixin, SQLModel, table=True):
    """One user's outbound sender account and encrypted credentials."""

    __tablename__ = "user_email_identities"
    __table_args__ = (UniqueConstraint("user_id", name="uq_user_email_identities_user"),)

    # Uniqueness (and its backing index) come from the table-level
    # ``uq_user_email_identities_user`` constraint above, so the column carries
    # only the FK -- no redundant column-level index/unique that would drift
    # from the migration.
    user_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
    )
    # Nullable so a NULL-tenant (system) user can still hold an identity; a
    # tenant delete cascades this row away with the rest of the tenant's data.
    tenant_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("tenants.id", ondelete="CASCADE"),
            nullable=True,
            index=True,
        ),
    )
    from_address: Optional[str] = Field(default=None, max_length=320)
    reply_to: Optional[str] = Field(default=None, max_length=320)
    provider: Optional[str] = Field(default=None, max_length=16)
    gmail_address: Optional[str] = Field(default=None, max_length=320)
    credentials_encrypted: Optional[str] = Field(
        default=None,
        sa_column=Column(Text, nullable=True),
    )
    resend_api_key_updated_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    # The user's own Gmail connector login the "gmail" provider sends through.
    # ``gmail_address`` is the mailbox Google reported for that login when it
    # was chosen, kept so previews can show the From line without a provider
    # call. A removed login clears the pointer, leaving the account not ready.
    gmail_account_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("connector_accounts.id", ondelete="SET NULL"),
            nullable=True,
            index=True,
        ),
    )
