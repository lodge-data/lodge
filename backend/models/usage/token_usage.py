"""Per-call LLM token usage records for cost metering and quotas.

Each successful LLM call appends a row here with prompt/completion token
counts and the computed dollar cost (derived from the model's
`input_price_per_1m` / `output_price_per_1m` at call time). Admins can
aggregate by user, provider, model, or time window.

Rows are retained indefinitely by default. An operator can prune stale
rows with a direct SQL DELETE if the table grows large; an automated
retention job is on the roadmap.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import Index
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin


class TokenUsage(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """A single LLM call's token consumption and cost."""

    __tablename__ = "token_usage"
    __table_args__ = (
        # Monthly-spend windows, read per LLM credential resolution and per
        # agent-loop iteration by backend.core.ops.spend_gate. The scope
        # columns alone leave the planner date-filtering every row that
        # scope ever wrote; these cover the predicate and carry the summed
        # column so the aggregate never touches the heap. Declared here as
        # well as in migration 0447 because the test schema is built by
        # ``SQLModel.metadata.create_all``, which never runs migrations.
        Index(
            "ix_token_usage_tenant_created",
            "tenant_id",
            "created_at",
            postgresql_include=["total_cost_usd"],
        ),
        Index(
            "ix_token_usage_user_created",
            "user_id",
            "created_at",
            postgresql_include=["total_cost_usd"],
        ),
    )

    user_id: Optional[uuid.UUID] = Field(default=None, foreign_key="users.id", index=True)
    provider: str = Field(max_length=32, index=True)
    payer: str = Field(default="lodge", max_length=16)
    admission_id: Optional[uuid.UUID] = Field(default=None, unique=True)
    model_id: str = Field(max_length=128, index=True)

    input_tokens: int = Field(default=0)
    output_tokens: int = Field(default=0)
    # Subset of input_tokens the provider served from its context cache.
    # Billed at the model's cached rate, not the full input rate. 0 when
    # the provider reports no cache hit or doesn't expose the split.
    cached_input_tokens: int = Field(default=0)

    # Cost in USD, computed at record time from the registry's per-1M prices.
    # Stored as two columns (not one combined) so the admin UI can show
    # the breakdown without re-running the model lookup.
    input_cost_usd: float = Field(default=0.0)
    output_cost_usd: float = Field(default=0.0)
    total_cost_usd: float = Field(default=0.0, index=True)

    # Optional link back to the conversation / pipeline that generated
    # the usage. Lets admins drill down from a big cost row to its cause.
    conversation_id: Optional[uuid.UUID] = Field(default=None, index=True)


class TokenUsageRead(SQLModel):
    """Individual usage record, for the per-user detail view."""

    id: uuid.UUID
    created_at: datetime
    user_id: Optional[uuid.UUID]
    provider: str
    model_id: str
    input_tokens: int
    output_tokens: int
    cached_input_tokens: int
    input_cost_usd: float
    output_cost_usd: float
    total_cost_usd: float
    conversation_id: Optional[uuid.UUID]


class UserUsageSummary(SQLModel):
    """Aggregated usage for a single user over a time window."""

    user_id: Optional[uuid.UUID]
    user_email: Optional[str]
    call_count: int
    total_input_tokens: int
    total_output_tokens: int
    total_cost_usd: float
