"""Deployment-wide OAuth registrations. Customer account tokens live separately."""

from sqlalchemy import Column, Text
from sqlmodel import Field, SQLModel

from backend.models.base import TimestampMixin, UUIDMixin


class PlatformOAuthApp(UUIDMixin, TimestampMixin, SQLModel, table=True):
    __tablename__ = "platform_oauth_apps"

    namespace: str = Field(max_length=128, unique=True)
    credentials_encrypted: str = Field(sa_column=Column(Text, nullable=False))
