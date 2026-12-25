"""
Persistent system settings that override values from environment / .env.

Allows admin UI to mutate runtime configuration without restarting the
container or editing files. Only a curated whitelist of keys is mutable.
"""

from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import Column
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin


class SystemSetting(TenantMixin, SQLModel, table=True):
    __tablename__ = "system_settings"

    key: str = Field(primary_key=True, max_length=128)
    value: Any = Field(default=None, sa_column=Column(JSONB))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_by: Optional[str] = Field(default=None, max_length=256)
