"""Catalog parsing and refresh orchestration for the LLM model registry."""

from __future__ import annotations

import logging
import math
from typing import Any, Optional

from sqlmodel import Session

from backend.core.llm.providers import PROVIDERS
from backend.core.llm.registry_constants import (
    _AI_MODEL_DIRECTORY_PROVIDER_MAP,
    _LITELLM_PROVIDER_MAP,
    _LITELLM_PROVIDER_PREFIXES,
    _MODEL_STRING_MAX_LEN,
    _PROVIDER_INGESTABLE_MODES,
    has_non_chat_marker,
)
from backend.core.llm.registry_fetch import fetch_ai_model_directory, fetch_litellm_pricing
from backend.core.llm.registry_store import (
    ListedIds,
    adds_unlisted_model,
    apply_seed_supplements,
    find_by_provider_and_id,
    upsert_model,
)

logger = logging.getLogger(__name__)


_INGESTABLE_MODES = {"chat", "embedding"}

# Sane bounds for the values LiteLLM ships. Reject inf/nan/negative; clamp
# context windows to a 32-bit-safe range to avoid Postgres overflow.
_MAX_PRICE_PER_1M = 10_000.0
_MAX_CONTEXT_WINDOW = 10_000_000


def _safe_float(value: Any) -> Optional[float]:
    if value is None:
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(result) or result < 0:
        return None
    return result


def _safe_context(value: Any) -> Optional[int]:
    f = _safe_float(value)
    if f is None or f <= 0:
        return None
    if f > _MAX_CONTEXT_WINDOW:
        return _MAX_CONTEXT_WINDOW
    return int(f)


def _empty_refresh_counts() -> dict[str, int]:
    return {
        "inserted": 0,
        "updated": 0,
        "seed_supplements": 0,
        "skipped_manual": 0,
        "skipped_unknown_provider": 0,
        "skipped_mode": 0,
        "skipped_unlisted": 0,
        "failures": 0,
    }


def _merge_counts(target: dict[str, int], source: dict[str, int]) -> None:
    for key, value in source.items():
        target[key] = target.get(key, 0) + value


def _provider_allows_mode(provider: str, mode: str) -> bool:
    provider_modes = _PROVIDER_INGESTABLE_MODES.get(provider, _INGESTABLE_MODES)
    return mode in provider_modes


def _string_set(value: Any) -> set[str]:
    if not isinstance(value, list):
        return set()
    return {str(item).lower() for item in value}


def _mode_from_ai_model_directory_model(model_id: str, spec: dict[str, Any]) -> str:
    """Classify an ai-model-directory model into Lodge's small mode set."""
    name = str(spec.get("name") or "")
    searchable = f"{model_id} {name}".lower()
    if "embedding" in searchable:
        return "embedding"
    if has_non_chat_marker(searchable):
        return ""

    modalities = spec.get("modalities")
    if not isinstance(modalities, dict):
        return ""
    output_modalities = _string_set(modalities.get("output"))
    input_modalities = _string_set(modalities.get("input"))
    if output_modalities != {"text"}:
        return ""
    if input_modalities and "text" not in input_modalities:
        return ""
    return "chat"


def _upsert_fetched_model(
    session: Session,
    *,
    provider: str,
    model_id: str,
    display_name: str,
    context_window: Optional[int],
    input_price_per_1m: Optional[float],
    output_price_per_1m: Optional[float],
    supports_tools: bool,
    supports_embedding: bool,
    supports_vision: bool = False,
    supports_reasoning: bool = False,
    embedding_dimensions: Optional[int] = None,
    cached_input_price_per_1m: Optional[float] = None,
) -> str:
    """Upsert one fetched model. Returns inserted | updated | skipped_manual | failures."""
    existing = find_by_provider_and_id(session, provider, model_id)
    if existing is not None and existing.source == "manual":
        return "skipped_manual"
    if existing is not None:
        context_window = context_window if context_window is not None else existing.context_window
        input_price_per_1m = (
            input_price_per_1m if input_price_per_1m is not None else existing.input_price_per_1m
        )
        output_price_per_1m = (
            output_price_per_1m if output_price_per_1m is not None else existing.output_price_per_1m
        )
        # Preserve a seeded/known cached rate when the upstream catalog
        # doesn't report one, so a refresh never silently drops the
        # discount and reverts the model to full-rate cached billing.
        cached_input_price_per_1m = (
            cached_input_price_per_1m
            if cached_input_price_per_1m is not None
            else existing.cached_input_price_per_1m
        )
    try:
        upsert_model(
            session=session,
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
            client_type="openai_compat",
            source="fetched",
        )
    except Exception:
        session.rollback()
        logger.exception("Catalog upsert failed for %s/%s", provider, model_id)
        return "failures"
    return "inserted" if existing is None else "updated"


def _price_per_1m_from_ai_model_directory(pricing: Any, key: str) -> Optional[float]:
    if not isinstance(pricing, dict):
        return None
    value = _safe_float(pricing.get(key))
    if value is None:
        return None
    return min(value, _MAX_PRICE_PER_1M)


def _refresh_from_ai_model_directory_data(
    session: Session, data: dict[str, Any], *, listed_ids: ListedIds | None = None
) -> dict[str, int]:
    """Merge ai-model-directory data for Lodge-vetted runtime providers."""
    counts = _empty_refresh_counts()

    for external_provider, provider_spec in data.items():
        if not isinstance(provider_spec, dict):
            continue
        models = provider_spec.get("models")
        model_count = len(models) if isinstance(models, dict) else 1
        our_provider = _AI_MODEL_DIRECTORY_PROVIDER_MAP.get(str(external_provider))
        if our_provider is None:
            counts["skipped_unknown_provider"] += model_count
            continue
        if not isinstance(models, dict):
            counts["failures"] += 1
            continue

        for raw_model_id, raw_model_spec in models.items():
            if not isinstance(raw_model_spec, dict):
                counts["failures"] += 1
                continue

            model_id = str(raw_model_spec.get("id") or raw_model_id)[:_MODEL_STRING_MAX_LEN]
            if adds_unlisted_model(session, listed_ids, our_provider, model_id):
                counts["skipped_unlisted"] += 1
                continue
            mode = _mode_from_ai_model_directory_model(model_id, raw_model_spec)
            if mode not in _INGESTABLE_MODES or not _provider_allows_mode(our_provider, mode):
                counts["skipped_mode"] += 1
                continue

            limit = raw_model_spec.get("limit")
            pricing = raw_model_spec.get("pricing")
            features = raw_model_spec.get("features")
            if not isinstance(limit, dict):
                limit = {}
            if not isinstance(features, dict):
                features = {}

            modalities = raw_model_spec.get("modalities")
            input_modalities = (
                _string_set(modalities.get("input")) if isinstance(modalities, dict) else set()
            )
            display_name = str(raw_model_spec.get("name") or model_id)[:_MODEL_STRING_MAX_LEN]
            counter = _upsert_fetched_model(
                session=session,
                provider=our_provider,
                model_id=model_id,
                display_name=display_name,
                context_window=_safe_context(limit.get("context")),
                input_price_per_1m=_price_per_1m_from_ai_model_directory(pricing, "input"),
                output_price_per_1m=_price_per_1m_from_ai_model_directory(pricing, "output"),
                cached_input_price_per_1m=_price_per_1m_from_ai_model_directory(
                    pricing, "cache_read"
                ),
                supports_tools=bool(features.get("tool_call")),
                supports_embedding=mode == "embedding",
                supports_vision="image" in input_modalities,
                supports_reasoning=bool(features.get("reasoning")),
            )
            counts[counter] += 1

    return counts


def _refresh_from_litellm_data(
    session: Session,
    data: dict[str, Any],
    *,
    allowed_providers: set[str] | None = None,
    listed_ids: ListedIds | None = None,
) -> dict[str, int]:
    counts = _empty_refresh_counts()

    for litellm_id, spec in data.items():
        if not isinstance(spec, dict):
            continue

        litellm_provider = spec.get("litellm_provider")
        our_provider = _LITELLM_PROVIDER_MAP.get(litellm_provider or "")
        if our_provider is None:
            if allowed_providers is None:
                counts["skipped_unknown_provider"] += 1
            continue
        if allowed_providers is not None and our_provider not in allowed_providers:
            continue

        # Filter by mode after provider gating so fallback counts are about
        # providers Lodge is actually considering for import.
        mode = spec.get("mode") or ""
        if mode not in _INGESTABLE_MODES:
            counts["skipped_mode"] += 1
            continue

        provider_modes = _PROVIDER_INGESTABLE_MODES.get(our_provider, _INGESTABLE_MODES)
        if mode not in provider_modes:
            counts["skipped_mode"] += 1
            continue

        model_id = litellm_id
        provider_prefixes = (
            f"{our_provider}/",
            *_LITELLM_PROVIDER_PREFIXES.get(our_provider, ()),
        )
        for provider_prefix in provider_prefixes:
            if model_id.startswith(provider_prefix):
                model_id = model_id[len(provider_prefix) :]
                break
        # Skip "azure/openai/..." style entries that include sub-providers.
        if "/" in model_id and our_provider != "openrouter":
            continue

        # Cap raw string lengths before any DB write so a malformed upstream
        # entry never produces a DataError mid-batch.
        model_id = model_id[:_MODEL_STRING_MAX_LEN]
        if adds_unlisted_model(session, listed_ids, our_provider, model_id):
            counts["skipped_unlisted"] += 1
            continue

        existing = find_by_provider_and_id(session, our_provider, model_id)
        if existing is not None and existing.source == "manual":
            counts["skipped_manual"] += 1
            continue

        # LiteLLM stores prices as USD per token; convert to per-1M with
        # bounds checking so a malformed upstream entry can't poison a row.
        input_per_token = _safe_float(spec.get("input_cost_per_token"))
        output_per_token = _safe_float(spec.get("output_cost_per_token"))
        cached_per_token = _safe_float(spec.get("cache_read_input_token_cost"))
        input_per_1m = input_per_token * 1_000_000 if input_per_token is not None else None
        output_per_1m = output_per_token * 1_000_000 if output_per_token is not None else None
        cached_per_1m = cached_per_token * 1_000_000 if cached_per_token is not None else None
        if input_per_1m is not None and input_per_1m > _MAX_PRICE_PER_1M:
            input_per_1m = _MAX_PRICE_PER_1M
        if output_per_1m is not None and output_per_1m > _MAX_PRICE_PER_1M:
            output_per_1m = _MAX_PRICE_PER_1M
        if cached_per_1m is not None and cached_per_1m > _MAX_PRICE_PER_1M:
            cached_per_1m = _MAX_PRICE_PER_1M

        supports_embedding = mode == "embedding"
        supports_tools = bool(spec.get("supports_function_calling"))
        supports_reasoning = bool(spec.get("supports_reasoning"))

        ctx = _safe_context(spec.get("max_input_tokens") or spec.get("max_tokens"))

        raw_display = spec.get("display_name") or model_id
        display_name = str(raw_display)[:_MODEL_STRING_MAX_LEN]

        counter = _upsert_fetched_model(
            session=session,
            provider=our_provider,
            model_id=model_id,
            display_name=display_name,
            context_window=ctx,
            input_price_per_1m=input_per_1m,
            output_price_per_1m=output_per_1m,
            cached_input_price_per_1m=cached_per_1m,
            supports_tools=supports_tools,
            supports_embedding=supports_embedding,
            supports_reasoning=supports_reasoning,
        )
        counts[counter] += 1

    return counts


def refresh_from_ai_model_directory(session: Session) -> dict[str, int]:
    """Pull ai-model-directory JSON and merge vetted providers into the registry."""
    counts = _refresh_from_ai_model_directory_data(session, fetch_ai_model_directory())
    counts["seed_supplements"] = apply_seed_supplements(session)

    logger.info(
        "ai-model-directory refresh: %d inserted, %d updated, %d seed supplements, "
        "%d manual, %d unknown provider, %d unsupported mode, %d failed",
        counts["inserted"],
        counts["updated"],
        counts["seed_supplements"],
        counts["skipped_manual"],
        counts["skipped_unknown_provider"],
        counts["skipped_mode"],
        counts["failures"],
    )
    return counts


def refresh_from_litellm(
    session: Session,
    *,
    allowed_providers: set[str] | None = None,
) -> dict[str, int]:
    """Pull LiteLLM JSON and merge into the registry. Returns counts."""
    counts = _refresh_from_litellm_data(
        session,
        fetch_litellm_pricing(),
        allowed_providers=allowed_providers,
    )
    counts["seed_supplements"] = apply_seed_supplements(session)

    logger.info(
        "LiteLLM refresh: %d inserted, %d updated, %d seed supplements, "
        "%d manual, %d unknown provider, %d non-llm mode, %d failed",
        counts["inserted"],
        counts["updated"],
        counts["seed_supplements"],
        counts["skipped_manual"],
        counts["skipped_unknown_provider"],
        counts["skipped_mode"],
        counts["failures"],
    )
    return counts


def refresh_model_catalog(
    session: Session, *, listed_ids: ListedIds | None = None
) -> dict[str, Any]:
    """Refresh from the best available catalogs without widening runtime support.

    ``listed_ids`` holds the providers whose own model list was read in this
    sync: for those, catalogs update existing rows but add only listed models.

    ai-model-directory is the primary catalog because it aggregates provider
    model metadata into a normalized schema. LiteLLM remains a secondary source
    for supported providers not currently covered by ai-model-directory
    (MiniMax today), and as a fallback if the primary catalog is unavailable.
    """
    counts = _empty_refresh_counts()
    sources: list[str] = []
    errors: list[str] = []

    ai_directory_ok = False
    try:
        ai_counts = _refresh_from_ai_model_directory_data(
            session, fetch_ai_model_directory(), listed_ids=listed_ids
        )
        _merge_counts(counts, ai_counts)
        sources.append("ai-model-directory")
        ai_directory_ok = True
    except Exception as exc:
        errors.append(f"ai-model-directory: {type(exc).__name__}: {str(exc)[:200]}")
        logger.exception("ai-model-directory refresh failed")

    # If ai-model-directory succeeded, use LiteLLM only for the already-vetted
    # providers it does not cover. If it failed, LiteLLM becomes the broad
    # fallback for all providers Lodge already knows how to call.
    litellm_allowed_providers = (
        # A provider whose endpoint the operator names (custom, an Azure
        # resource) has no public catalogue; its models are added by hand.
        {"minimax"}
        if ai_directory_ok
        else {name for name, spec in PROVIDERS.items() if not spec.requires_api_base}
    )
    try:
        if litellm_allowed_providers:
            _merge_counts(
                counts,
                _refresh_from_litellm_data(
                    session,
                    fetch_litellm_pricing(),
                    allowed_providers=litellm_allowed_providers,
                    listed_ids=listed_ids,
                ),
            )
            sources.append("litellm")
    except Exception as exc:
        errors.append(f"litellm: {type(exc).__name__}: {str(exc)[:200]}")
        logger.exception("LiteLLM fallback refresh failed")

    if not sources:
        raise RuntimeError("; ".join(errors) or "no model catalog sources succeeded")

    # Fill in anything public catalogs don't know about yet. Runs after catalog
    # passes so fetched data wins over our curated fallback rows.
    counts["seed_supplements"] = apply_seed_supplements(session, listed_ids=listed_ids)
    logger.info(
        "Model catalog refresh from %s: %s%s",
        ", ".join(sources),
        counts,
        f" errors={errors}" if errors else "",
    )
    return {**counts, "sources": sources, "errors": errors}


__all__ = [
    "refresh_from_ai_model_directory",
    "refresh_from_litellm",
    "refresh_model_catalog",
    "_empty_refresh_counts",
    "_merge_counts",
    "_mode_from_ai_model_directory_model",
    "_provider_allows_mode",
    "_refresh_from_ai_model_directory_data",
    "_refresh_from_litellm_data",
    "_safe_context",
    "_safe_float",
]
