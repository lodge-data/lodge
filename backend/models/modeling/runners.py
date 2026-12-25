"""Registered self-hosted model runners.

A runner is a daemon on an operator-managed host that pulls admitted model runs
from Lodge over HTTPS. Lodge never connects to the host. The runner proves its
identity with a bearer token; only the token's SHA-256 digest is stored.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import CheckConstraint, Column, DateTime, ForeignKey, Index, Text, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlmodel import Field, SQLModel, UniqueConstraint

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin

#: Runner names and labels: lowercase, starting with a letter or digit.
RUNNER_LABEL_PATTERN = r"^[a-z0-9][a-z0-9_.-]{0,63}$"
MAX_RUNNER_LABELS = 16


class ModelComputeRunner(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """One registered runner host and the labels of work it may claim."""

    __tablename__ = "model_compute_runners"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "name",
            name="uq_model_compute_runners_tenant_name",
            postgresql_nulls_not_distinct=True,
        ),
        Index("uq_model_compute_runners_token_hash", "token_hash", unique=True),
        CheckConstraint(
            f"cardinality(labels) BETWEEN 1 AND {MAX_RUNNER_LABELS}",
            name="ck_model_compute_runners_labels",
        ),
        CheckConstraint("char_length(token_hash) = 64", name="ck_model_compute_runners_hash"),
        CheckConstraint(
            "(enabled AND disabled_at IS NULL) OR (NOT enabled AND disabled_at IS NOT NULL)",
            name="ck_model_compute_runners_disabled",
        ),
    )

    name: str = Field(max_length=64)
    labels: list[str] = Field(sa_column=Column(ARRAY(Text()), nullable=False))
    token_hash: str = Field(max_length=64)
    #: First characters of the token, shown so an operator can tell tokens apart.
    token_prefix: str = Field(max_length=16)
    enabled: bool = Field(
        default=True,
        sa_column_kwargs={"nullable": False, "server_default": text("true")},
    )
    last_seen_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    last_seen_version: Optional[str] = Field(default=None, max_length=64)
    inference_state: dict = Field(
        default_factory=dict, sa_column=Column(JSONB, nullable=False, server_default="{}")
    )
    created_by: uuid.UUID = Field(
        sa_column=Column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True)
    )
    disabled_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )


__all__ = ["MAX_RUNNER_LABELS", "RUNNER_LABEL_PATTERN", "ModelComputeRunner"]
