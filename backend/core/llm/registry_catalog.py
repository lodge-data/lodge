"""Catalog refresh orchestration for the LLM model registry.

Merges public catalogs in priority order (``models.dev``, ``ai-model-directory``,
``litellm``) across every supported provider so new releases and missing prices
are picked up from whichever source lands them first, without clobbering richer
metadata from higher-priority sources or manual admin edits.
"""

from __future__ import annotations

import logging
from typing import Any, Optional

from sqlmodel import Session

from backend.core.llm.catalog_sources import (
    _MAX_PRICE_PER_1M,
    CatalogModelSpec,
    _mode_from_modalities_spec,
    _provider_allows_mode,
    _safe_context,
    _safe_float,
    _string_set,
    parse_ai_model_directory_catalog,
    parse_azure_base_metadata,
    parse_litellm_catalog,
    parse_models_dev_catalog,
)
from backend.core.llm.providers import PROVIDERS
from backend.core.llm.registry_fetch import (
    fetch_ai_model_directory,
    fetch_litellm_pricing,
    fetch_models_dev,
)
from backend.core.llm.registry_store import (
    ListedIds,
    adds_unlisted_model,
    apply_seed_supplements,
    find_by_provider_and_id,
    upsert_model,
)

logger = logging.getLogger(__name__)

# Compatibility alias for existing imports.
_mode_from_ai_model_directory_model = _mode_from_modalities_spec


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


def _default_client_type(provider: str) -> str:
    spec = PROVIDERS.get(provider)
    return spec.client_type if spec is not None else "openai_compat"


def _apply_catalog_spec(
    session: Session,
    spec: CatalogModelSpec,
    *,
    fill_only: bool = False,
) -> str:
    """Upsert one normalized catalog spec.

    When ``fill_only`` is True (a lower-priority source in the same refresh
    run seeing a model already updated by a higher-priority source), only
    missing prices/context/display names and ``True`` capability flags are
    filled in so higher-priority metadata is never clobbered.
    """
    existing = find_by_provider_and_id(session, spec.provider, spec.model_id)
    if existing is not None and existing.source == "manual":
        return "skipped_manual"

    if existing is None:
        display_name = spec.display_name or spec.model_id
        context_window = spec.context_window
        input_price = spec.input_price_per_1m
        output_price = spec.output_price_per_1m
        cached_price = spec.cached_input_price_per_1m
        supports_tools = bool(spec.supports_tools)
        supports_vision = bool(spec.supports_vision)
        supports_reasoning = bool(spec.supports_reasoning)
        embedding_dimensions = None
        client_type = _default_client_type(spec.provider)
    else:
        if fill_only:
            display_name = (
                existing.display_name
                if existing.display_name and existing.display_name != existing.model_id
                else (spec.display_name or existing.display_name)
            )
            context_window = (
                existing.context_window
                if existing.context_window is not None
                else spec.context_window
            )
            input_price = (
                existing.input_price_per_1m
                if existing.input_price_per_1m is not None
                else spec.input_price_per_1m
            )
            output_price = (
                existing.output_price_per_1m
                if existing.output_price_per_1m is not None
                else spec.output_price_per_1m
            )
            cached_price = (
                existing.cached_input_price_per_1m
                if existing.cached_input_price_per_1m is not None
                else spec.cached_input_price_per_1m
            )
            supports_tools = bool(existing.supports_tools or spec.supports_tools)
            supports_vision = bool(existing.supports_vision or spec.supports_vision)
            supports_reasoning = bool(existing.supports_reasoning or spec.supports_reasoning)
        else:
            display_name = (
                spec.display_name
                if spec.display_name and spec.display_name != spec.model_id
                else (existing.display_name or spec.display_name or spec.model_id)
            )
            context_window = (
                spec.context_window if spec.context_window is not None else existing.context_window
            )
            input_price = (
                spec.input_price_per_1m
                if spec.input_price_per_1m is not None
                else existing.input_price_per_1m
            )
            output_price = (
                spec.output_price_per_1m
                if spec.output_price_per_1m is not None
                else existing.output_price_per_1m
            )
            # Preserve a known cached rate when an upstream catalog omits one.
            cached_price = (
                spec.cached_input_price_per_1m
                if spec.cached_input_price_per_1m is not None
                else existing.cached_input_price_per_1m
            )
            supports_tools = (
                spec.supports_tools if spec.supports_tools is not None else existing.supports_tools
            )
            supports_vision = (
                spec.supports_vision
                if spec.supports_vision is not None
                else existing.supports_vision
            )
            supports_reasoning = (
                spec.supports_reasoning
                if spec.supports_reasoning is not None
                else existing.supports_reasoning
            )
        embedding_dimensions = existing.embedding_dimensions
        # Preserve explicit transport overrides (e.g. responses_websocket).
        client_type = existing.client_type or _default_client_type(spec.provider)

    try:
        upsert_model(
            session=session,
            provider=spec.provider,
            model_id=spec.model_id,
            display_name=display_name,
            context_window=context_window,
            input_price_per_1m=input_price,
            output_price_per_1m=output_price,
            cached_input_price_per_1m=cached_price,
            supports_tools=supports_tools,
            supports_embedding=spec.mode == "embedding",
            supports_vision=supports_vision,
            supports_reasoning=supports_reasoning,
            embedding_dimensions=embedding_dimensions,
            client_type=client_type,
            source="fetched",
        )
    except Exception:
        session.rollback()
        logger.exception("Catalog upsert failed for %s/%s", spec.provider, spec.model_id)
        return "failures"
    return "inserted" if existing is None else "updated"


def _apply_catalog_specs(
    session: Session,
    specs: list[CatalogModelSpec],
    stats: dict[str, int],
    *,
    listed_ids: ListedIds | None = None,
    seen_in_run: set[tuple[str, str]] | None = None,
) -> dict[str, int]:
    counts = _empty_refresh_counts()
    _merge_counts(counts, stats)
    for spec in specs:
        if adds_unlisted_model(session, listed_ids, spec.provider, spec.model_id):
            counts["skipped_unlisted"] += 1
            continue
        key = (spec.provider, spec.model_id)
        fill_only = seen_in_run is not None and key in seen_in_run
        outcome = _apply_catalog_spec(session, spec, fill_only=fill_only)
        counts[outcome] += 1
        if seen_in_run is not None and outcome in {"inserted", "updated"}:
            seen_in_run.add(key)
    return counts


def _refresh_from_models_dev_data(
    session: Session,
    data: dict[str, Any],
    *,
    listed_ids: ListedIds | None = None,
    seen_in_run: set[tuple[str, str]] | None = None,
) -> dict[str, int]:
    specs, stats = parse_models_dev_catalog(data)
    return _apply_catalog_specs(
        session, specs, stats, listed_ids=listed_ids, seen_in_run=seen_in_run
    )


def _refresh_from_ai_model_directory_data(
    session: Session,
    data: dict[str, Any],
    *,
    listed_ids: ListedIds | None = None,
    seen_in_run: set[tuple[str, str]] | None = None,
) -> dict[str, int]:
    """Merge ai-model-directory data for Lodge-vetted runtime providers."""
    specs, stats = parse_ai_model_directory_catalog(data)
    return _apply_catalog_specs(
        session, specs, stats, listed_ids=listed_ids, seen_in_run=seen_in_run
    )


def _refresh_from_litellm_data(
    session: Session,
    data: dict[str, Any],
    *,
    allowed_providers: set[str] | None = None,
    listed_ids: ListedIds | None = None,
    seen_in_run: set[tuple[str, str]] | None = None,
) -> dict[str, int]:
    specs, stats = parse_litellm_catalog(data, allowed_providers=allowed_providers)
    return _apply_catalog_specs(
        session, specs, stats, listed_ids=listed_ids, seen_in_run=seen_in_run
    )


def refresh_from_models_dev(session: Session) -> dict[str, int]:
    """Pull models.dev JSON and merge vetted providers into the registry."""
    counts = _refresh_from_models_dev_data(session, fetch_models_dev())
    counts["seed_supplements"] = apply_seed_supplements(session)
    logger.info("models.dev refresh: %s", counts)
    return counts


def refresh_from_ai_model_directory(session: Session) -> dict[str, int]:
    """Pull ai-model-directory JSON and merge vetted providers into the registry."""
    counts = _refresh_from_ai_model_directory_data(session, fetch_ai_model_directory())
    counts["seed_supplements"] = apply_seed_supplements(session)
    logger.info("ai-model-directory refresh: %s", counts)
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
    logger.info("LiteLLM refresh: %s", counts)
    return counts


def refresh_model_catalog(
    session: Session,
    *,
    listed_ids: ListedIds | None = None,
    azure_base_metadata: Optional[dict[str, CatalogModelSpec]] = None,
) -> dict[str, Any]:
    """Refresh from all available public catalogs without widening runtime support.

    ``listed_ids`` holds the providers whose own model list was read in this
    sync: for those, catalogs update existing rows but add only listed models.

    Sources run in priority order: ``models.dev`` -> ``ai-model-directory`` ->
    ``litellm``. Each later source adds models earlier sources lacked and fills
    in any missing prices, context windows, or capability flags without
    clobbering higher-priority data or manual edits.
    """
    counts = _empty_refresh_counts()
    sources: list[str] = []
    errors: list[str] = []
    seen_in_run: set[tuple[str, str]] = set()
    models_dev_data: dict[str, Any] | None = None
    litellm_data: dict[str, Any] | None = None

    try:
        models_dev_data = fetch_models_dev()
        _merge_counts(
            counts,
            _refresh_from_models_dev_data(
                session,
                models_dev_data,
                listed_ids=listed_ids,
                seen_in_run=seen_in_run,
            ),
        )
        sources.append("models.dev")
    except Exception as exc:
        errors.append(f"models.dev: {type(exc).__name__}: {str(exc)[:200]}")
        logger.exception("models.dev refresh failed")

    try:
        _merge_counts(
            counts,
            _refresh_from_ai_model_directory_data(
                session,
                fetch_ai_model_directory(),
                listed_ids=listed_ids,
                seen_in_run=seen_in_run,
            ),
        )
        sources.append("ai-model-directory")
    except Exception as exc:
        errors.append(f"ai-model-directory: {type(exc).__name__}: {str(exc)[:200]}")
        logger.exception("ai-model-directory refresh failed")

    litellm_allowed_providers = {
        name for name, spec in PROVIDERS.items() if not spec.requires_api_base
    }
    try:
        litellm_data = fetch_litellm_pricing()
        _merge_counts(
            counts,
            _refresh_from_litellm_data(
                session,
                litellm_data,
                allowed_providers=litellm_allowed_providers,
                listed_ids=listed_ids,
                seen_in_run=seen_in_run,
            ),
        )
        sources.append("litellm")
    except Exception as exc:
        errors.append(f"litellm: {type(exc).__name__}: {str(exc)[:200]}")
        logger.exception("LiteLLM refresh failed")

    if azure_base_metadata is not None:
        azure_base_metadata.update(
            parse_azure_base_metadata(
                models_dev_data=models_dev_data,
                litellm_data=litellm_data,
            )
        )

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
    "CatalogModelSpec",
    "_MAX_PRICE_PER_1M",
    "_empty_refresh_counts",
    "_merge_counts",
    "_mode_from_ai_model_directory_model",
    "_provider_allows_mode",
    "_refresh_from_ai_model_directory_data",
    "_refresh_from_litellm_data",
    "_refresh_from_models_dev_data",
    "_safe_context",
    "_safe_float",
    "_string_set",
    "refresh_from_ai_model_directory",
    "refresh_from_litellm",
    "refresh_from_models_dev",
    "refresh_model_catalog",
]
