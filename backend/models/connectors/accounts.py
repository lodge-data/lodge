"""Reusable provider credentials, independent of project connector bindings."""

import uuid
from typing import Any

from sqlalchemy import Column, ForeignKey, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin


class ConnectorAccount(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    __tablename__ = "connector_accounts"

    owner_user_id: uuid.UUID | None = Field(
        default=None, sa_column=Column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    )
    connector_type: str = Field(max_length=64)
    display_name: str = Field(max_length=256)
    credentials_encrypted: str = Field(sa_column=Column(Text, nullable=False))
    audience: str = Field(default="personal", max_length=16)
    project_ids: list[str] = Field(default_factory=list, sa_column=Column(JSONB, nullable=False))
    allowed_actions: list[str] = Field(
        default_factory=lambda: ["read"], sa_column=Column(JSONB, nullable=False)
    )
    resource_config: dict[str, Any] = Field(
        default_factory=dict, sa_column=Column(JSONB, nullable=False)
    )
    background_enabled: bool = Field(default=False)
    status: str = Field(default="active", max_length=16)
    #: The provider's stable id for the account these credentials belong to.
    provider_subject: str | None = Field(default=None, sa_column=Column(Text, nullable=True))
    #: How people know that account: an email, or a name where the provider has none.
    provider_login: str | None = Field(default=None, sa_column=Column(Text, nullable=True))
    #: The account this login used before its owner last switched it to another one.
    previous_provider_login: str | None = Field(default=None, sa_column=Column(Text, nullable=True))
