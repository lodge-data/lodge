import uuid
from datetime import datetime
from typing import Optional

from sqlmodel import Field, SQLModel

from backend.models.base import TimestampMixin, UUIDMixin


class PasswordSetupToken(UUIDMixin, TimestampMixin, SQLModel, table=True):
    __tablename__ = "password_setup_tokens"

    user_id: uuid.UUID = Field(foreign_key="users.id", index=True)
    token_hash: str = Field(index=True, unique=True, max_length=64)
    expires_at: datetime = Field(index=True)
    used_at: Optional[datetime] = Field(default=None, index=True)
    created_by_user_id: Optional[uuid.UUID] = Field(
        default=None,
        foreign_key="users.id",
        index=True,
    )
    # True when the link was emailed to the user's address; consuming
    # such a token proves mailbox ownership and stamps
    # ``users.email_verified_at``. server_default so bulk writers that
    # omit the column agree with metadata-built test schemas.
    delivered_via_email: bool = Field(
        default=False,
        sa_column_kwargs={"server_default": "false"},
    )
