"""Database operations for the LLM model registry."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any, Optional

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import object_session
from sqlmodel import Session, select

from backend.core.llm.providers import PROVIDERS, provider_configured, provider_credentials
from backend.core.llm.seed_models import SEED_MODELS
from backend.models.pipelines.llm_models import LLMModel

logger = logging.getLogger(__name__)

#: Model ids each provider's own list returned in this sync, by provider. A
#: public catalog or the seed may describe and price any row but may not add
#: a model a listed provider does not list.
ListedIds = Mapping[str, set[str]]


def split_model_reference(reference: str) -> tuple[Optional[str], str]:
    """Split ``provider:model`` into its parts; a bare or unknown-prefix id has no provider."""
    provider_name, separator, bare_id = reference.partition(":")
    if separator and provider_name in PROVIDERS:
        return provider_name, bare_id
    return None, reference


def _unlisted(listed_ids: ListedIds | None, provider: str, model_id: str) -> bool:
    return (
        listed_ids is not None and provider in listed_ids and model_id not in listed_ids[provider]
    )


def adds_unlisted_model(
    session: Session, listed_ids: ListedIds | None, provider: str, model_id: str
) -> bool:
    """True when writing this model would add a row its provider's list left out."""
    return _unlisted(listed_ids, provider, model_id) and (
        find_by_provider_and_id(session, provider, model_id) is None
    )


def _insert_seed_row(session: Session, spec: dict[str, Any]) -> bool:
    """Insert one SEED_MODELS spec as source='builtin'. Returns True on insert.

    Per-row commit with rollback-on-IntegrityError so concurrent worker
    startups don't crash on the unique constraint when both try to
    seed the same row.
    """
    try:
        row = LLMModel(**spec, source="builtin", enabled=True)
        session.add(row)
        session.commit()
        return True
    except IntegrityError:
        session.rollback()
        return False


def bootstrap_seed(session: Session) -> int:
    """Insert SEED_MODELS rows if the table is empty. Returns count inserted."""
    existing = session.exec(select(LLMModel).limit(1)).first()
    if existing is not None:
        return 0
    inserted = sum(_insert_seed_row(session, spec) for spec in SEED_MODELS)
    if inserted:
        logger.info("Seeded %d models into llm_models", inserted)
    return inserted


#: Price fields a seed fills on an existing row only when the row has none.
_SEED_PRICE_FIELDS = ("input_price_per_1m", "output_price_per_1m", "cached_input_price_per_1m")


def apply_seed_supplements(session: Session, *, listed_ids: ListedIds | None = None) -> int:
    """Insert SEED_MODELS entries that aren't already present.

    ``listed_ids`` holds the model ids each provider's own list returned in
    this sync; a seed for a listed provider that the provider does not list
    is not inserted, since the provider no longer offers it.

    Runs on non-empty tables so existing installs pick up models
    added to SEED_MODELS after deployment (MiniMax ships variants
    faster than public catalogs catch up). An existing row keeps every
    value it has, so upstream pricing and manual edits win. A non-manual
    row whose price is missing takes the seed's price for that field:
    provider catalogs such as OpenAI's list models without prices, and an
    unpriced row meters as free and cannot back a cost cap.
    """
    inserted = 0
    priced = 0
    for spec in SEED_MODELS:
        existing = find_by_provider_and_id(session, spec["provider"], spec["model_id"])
        if existing is None:
            if _unlisted(listed_ids, spec["provider"], spec["model_id"]):
                continue
            if _insert_seed_row(session, spec):
                inserted += 1
            continue
        if existing.source != "manual" and _fill_missing_prices(existing, spec):
            session.add(existing)
            priced += 1
    if priced:
        session.commit()
        logger.info("Filled seed prices on %d unpriced llm_models rows", priced)
    if inserted:
        logger.info("Applied %d seed supplements to llm_models", inserted)
    return inserted


def _fill_missing_prices(row: LLMModel, spec: dict[str, Any]) -> bool:
    """Copy the seed's price onto each price field the row lacks. True when any changed."""
    changed = False
    for field in _SEED_PRICE_FIELDS:
        if getattr(row, field) is None and spec.get(field) is not None:
            setattr(row, field, spec[field])
            changed = True
    return changed


def resolve_credentials_for_model_id(
    session: Session, model_id: str
) -> Optional[tuple[LLMModel, str, str]]:
    """Resolve a provider-qualified reference or an unambiguous legacy model ID.

    Return (model, api_key, api_base), or None if the model is unavailable.
    """
    provider_name, bare_id = split_model_reference(model_id)
    query = select(LLMModel).where(LLMModel.model_id == bare_id)
    if provider_name is not None:
        query = query.where(LLMModel.provider == provider_name)
    candidates = session.exec(query).all()
    if len(candidates) > 1:
        raise RuntimeError(
            "This model name belongs to multiple providers. Select a provider and model."
        )
    for candidate in candidates:
        if model_is_available(candidate):
            provider = PROVIDERS[candidate.provider]
            api_key, api_base = provider_credentials(candidate.provider, session)
            if api_key:
                return candidate, api_key, api_base or provider.default_api_base
    return None


def list_models(session: Session, *, only_available: bool = False) -> list[LLMModel]:
    """List all models, optionally filtered to available ones."""
    rows = session.exec(
        select(LLMModel).order_by(LLMModel.provider, LLMModel.model_id)  # type: ignore[arg-type]
    ).all()
    if only_available:
        availability: dict[tuple[str, str], bool] = {}
        available = []
        for row in rows:
            if not row.enabled:
                continue
            key = (row.provider, row.client_type)
            if key not in availability:
                availability[key] = model_is_available(row)
            if availability[key]:
                available.append(row)
        return available
    return list(rows)


def model_is_available(model: LLMModel) -> bool:
    """Availability follows provider authentication, never a stale model transport label."""
    if not model.enabled:
        return False
    provider = PROVIDERS.get(model.provider)
    if provider is None:
        return False
    if provider.client_type not in {
        "openai_compat",
        "responses_websocket",
        "chatgpt_codex",
    }:
        return False
    session = object_session(model)
    if isinstance(session, Session):
        return provider_configured(model.provider, session)
    return provider_configured(model.provider)


def find_by_provider_and_id(session: Session, provider: str, model_id: str) -> Optional[LLMModel]:
    return session.exec(
        select(LLMModel).where(
            LLMModel.provider == provider,
            LLMModel.model_id == model_id,
        )
    ).first()


def upsert_model(
    session: Session,
    *,
    provider: str,
    model_id: str,
    display_name: str,
    context_window: Optional[int] = None,
    input_price_per_1m: Optional[float] = None,
    output_price_per_1m: Optional[float] = None,
    cached_input_price_per_1m: Optional[float] = None,
    supports_tools: bool = False,
    supports_embedding: bool = False,
    supports_vision: bool = False,
    supports_reasoning: bool = False,
    embedding_dimensions: Optional[int] = None,
    client_type: str = "openai_compat",
    source: str = "manual",
) -> LLMModel:
    existing = find_by_provider_and_id(session, provider, model_id)
    if existing is None:
        row = LLMModel(
            provider=provider,
            model_id=model_id,
            display_name=display_name,
            context_window=context_window,
            input_price_per_1m=input_price_per_1m,
            output_price_per_1m=output_price_per_1m,
            cached_input_price_per_1m=cached_input_price_per_1m,
            supports_tools=supports_tools,
            supports_embedding=supports_embedding,
            supports_vision=supports_vision,
            supports_reasoning=supports_reasoning,
            embedding_dimensions=embedding_dimensions,
            client_type=client_type,
            source=source,
            enabled=True,
        )
        session.add(row)
        session.commit()
        session.refresh(row)
        return row
    # Don't overwrite manual edits.
    if existing.source == "manual" and source == "fetched":
        return existing
    existing.display_name = display_name
    existing.context_window = context_window
    existing.input_price_per_1m = input_price_per_1m
    existing.output_price_per_1m = output_price_per_1m
    existing.cached_input_price_per_1m = cached_input_price_per_1m
    existing.supports_tools = supports_tools
    existing.supports_embedding = supports_embedding
    existing.supports_vision = supports_vision
    existing.supports_reasoning = supports_reasoning
    existing.embedding_dimensions = embedding_dimensions
    existing.client_type = client_type
    existing.source = source
    session.add(existing)
    session.commit()
    session.refresh(existing)
    return existing


__all__ = [
    "apply_seed_supplements",
    "bootstrap_seed",
    "find_by_provider_and_id",
    "list_models",
    "model_is_available",
    "resolve_credentials_for_model_id",
    "upsert_model",
    "_insert_seed_row",
]
