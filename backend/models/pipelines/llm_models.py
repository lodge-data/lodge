"""LLM model registry.

A row per (provider, model_id). Populated from a curated seed at first
boot, kept current by the daily catalog sync (each provider's own model
list plus public pricing catalogs), editable by admins.
The agent and embedding pickers in System Config source their dropdown
options from this table, filtered to models whose provider has
credentials configured.
"""

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import Column, DateTime
from sqlmodel import Field, SQLModel, UniqueConstraint

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin


class LLMModel(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    __tablename__ = "llm_models"
    __table_args__ = (UniqueConstraint("provider", "model_id", name="uq_llm_models_provider_id"),)

    provider: str = Field(max_length=64, index=True)
    model_id: str = Field(max_length=256)
    display_name: str = Field(max_length=256)
    context_window: Optional[int] = Field(default=None)
    input_price_per_1m: Optional[float] = Field(default=None)  # USD per 1M tokens
    output_price_per_1m: Optional[float] = Field(default=None)
    # USD per 1M cached (context-cache hit) input tokens. Providers bill
    # cache reads far cheaper than fresh input (Gemini 3.5 Flash: $0.15 vs
    # $1.50). Null means "no separate cached rate" — the cost path then
    # bills cached tokens at input_price_per_1m, i.e. no discount.
    cached_input_price_per_1m: Optional[float] = Field(default=None)
    supports_tools: bool = Field(default=False)
    supports_embedding: bool = Field(default=False)
    # Whether the model accepts image input (vision). Gates the agent's
    # render-and-visually-verify loop: vision models receive rendered
    # deliverable pages as image content blocks; non-vision models fall
    # back to structural/text verification of the same artifact.
    supports_vision: bool = Field(default=False)
    # Enables reasoning request parameters and encrypted reasoning replay on
    # native Responses transports. False keeps non-reasoning models valid.
    supports_reasoning: bool = Field(default=False)
    embedding_dimensions: Optional[int] = Field(default=None)
    client_type: str = Field(default="openai_compat", max_length=32)
    source: str = Field(default="builtin", max_length=32)  # builtin | fetched | manual
    enabled: bool = Field(default=True)
    # When the catalog sync found the provider no longer offers this model and
    # disabled the row. Rows are never deleted (usage rows name them); a model
    # the provider offers again is re-enabled and this clears.
    retired_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )


def model_pricing_needed(model: "LLMModel") -> bool:
    """True when Lodge cannot meter this model, so Lodge-paid admission refuses it.

    Matches ``ai_funding.admit_ai_call``: an embedding needs an input price, a
    chat model needs input and output prices. A customer's own key still works.
    """
    if model.input_price_per_1m is None:
        return True
    return not model.supports_embedding and model.output_price_per_1m is None


class LLMModelRead(SQLModel):
    id: uuid.UUID
    provider: str
    model_id: str
    display_name: str
    context_window: Optional[int] = None
    input_price_per_1m: Optional[float] = None
    output_price_per_1m: Optional[float] = None
    cached_input_price_per_1m: Optional[float] = None
    supports_tools: bool
    supports_embedding: bool
    supports_vision: bool = False
    supports_reasoning: bool = False
    embedding_dimensions: Optional[int] = None
    client_type: str
    source: str
    enabled: bool
    retired_at: Optional[datetime] = None
    available: bool = False  # populated by the endpoint based on provider creds
    pricing_needed: bool = False  # populated by the endpoint


class LLMModelCreate(SQLModel):
    provider: str
    model_id: str
    display_name: str
    context_window: Optional[int] = None
    input_price_per_1m: Optional[float] = None
    output_price_per_1m: Optional[float] = None
    cached_input_price_per_1m: Optional[float] = None
    supports_tools: bool = False
    supports_embedding: bool = False
    supports_vision: bool = False
    supports_reasoning: bool = False
    embedding_dimensions: Optional[int] = None
    client_type: str = "openai_compat"


class LLMModelUpdate(SQLModel):
    display_name: Optional[str] = None
    context_window: Optional[int] = None
    input_price_per_1m: Optional[float] = None
    output_price_per_1m: Optional[float] = None
    cached_input_price_per_1m: Optional[float] = None
    supports_tools: Optional[bool] = None
    supports_embedding: Optional[bool] = None
    supports_vision: Optional[bool] = None
    supports_reasoning: Optional[bool] = None
    embedding_dimensions: Optional[int] = None
    enabled: Optional[bool] = None
