"""Pure parsers that normalize public LLM catalogs into one model shape.

No database or network I/O here: every public catalog source (``models.dev``,
``ai-model-directory``, and LiteLLM) maps into :class:`CatalogModelSpec` so
``registry_catalog`` can coalesce them without duplicating normalization or
bounds checks.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Optional

from backend.core.llm.registry_constants import (
    _AI_MODEL_DIRECTORY_PROVIDER_MAP,
    _LITELLM_PROVIDER_MAP,
    _LITELLM_PROVIDER_PREFIXES,
    _MODEL_STRING_MAX_LEN,
    _MODELS_DEV_PROVIDER_MAP,
    _PROVIDER_INGESTABLE_MODES,
    has_non_chat_marker,
)

_INGESTABLE_MODES = {"chat", "embedding"}

# Sane bounds for upstream catalog numbers. Reject inf/nan/negative; clamp
# context windows to a 32-bit-safe range to avoid Postgres overflow.
_MAX_PRICE_PER_1M = 10_000.0
_MAX_CONTEXT_WINDOW = 10_000_000


@dataclass(frozen=True)
class CatalogModelSpec:
    """One normalized model entry extracted from a public catalog."""

    provider: str
    model_id: str
    display_name: str
    mode: str
    context_window: Optional[int] = None
    input_price_per_1m: Optional[float] = None
    output_price_per_1m: Optional[float] = None
    cached_input_price_per_1m: Optional[float] = None
    supports_tools: Optional[bool] = None
    supports_vision: Optional[bool] = None
    supports_reasoning: Optional[bool] = None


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


def _clamp_price_per_1m(value: Any) -> Optional[float]:
    parsed = _safe_float(value)
    if parsed is None:
        return None
    return min(parsed, _MAX_PRICE_PER_1M)


def _price_per_token_to_1m(value: Any) -> Optional[float]:
    per_token = _safe_float(value)
    if per_token is None:
        return None
    return min(per_token * 1_000_000, _MAX_PRICE_PER_1M)


def _provider_allows_mode(provider: str, mode: str) -> bool:
    provider_modes = _PROVIDER_INGESTABLE_MODES.get(provider, _INGESTABLE_MODES)
    return mode in provider_modes


def _string_set(value: Any) -> set[str]:
    if not isinstance(value, list):
        return set()
    return {str(item).lower() for item in value}


def _mode_from_modalities_spec(model_id: str, spec: dict[str, Any]) -> str:
    """Classify a ``models.dev`` / ``ai-model-directory`` entry into chat/embedding."""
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


def _parse_provider_map_catalog(
    data: dict[str, Any],
    *,
    provider_map: dict[str, str],
    pricing_key: str,
    nested_features: bool,
) -> tuple[list[CatalogModelSpec], dict[str, int]]:
    """Shared parser for ``models.dev`` and ``ai-model-directory``."""
    specs: list[CatalogModelSpec] = []
    stats = {"skipped_unknown_provider": 0, "skipped_mode": 0, "failures": 0}
    if not isinstance(data, dict):
        return specs, stats

    for external_provider, provider_spec in data.items():
        if not isinstance(provider_spec, dict):
            continue
        models = provider_spec.get("models")
        model_count = len(models) if isinstance(models, dict) else 1
        our_provider = provider_map.get(str(external_provider))
        if our_provider is None:
            stats["skipped_unknown_provider"] += model_count
            continue
        if not isinstance(models, dict):
            stats["failures"] += 1
            continue

        for raw_model_id, raw_spec in models.items():
            if not isinstance(raw_spec, dict):
                stats["failures"] += 1
                continue
            model_id = str(raw_spec.get("id") or raw_model_id)[:_MODEL_STRING_MAX_LEN]
            mode = _mode_from_modalities_spec(model_id, raw_spec)
            if mode not in _INGESTABLE_MODES or not _provider_allows_mode(our_provider, mode):
                stats["skipped_mode"] += 1
                continue

            raw_limit = raw_spec.get("limit")
            limit: dict[str, Any] = raw_limit if isinstance(raw_limit, dict) else {}
            raw_pricing = raw_spec.get(pricing_key)
            pricing: dict[str, Any] = raw_pricing if isinstance(raw_pricing, dict) else {}
            raw_features = raw_spec.get("features") if nested_features else raw_spec
            features: dict[str, Any] = raw_features if isinstance(raw_features, dict) else {}
            modalities = raw_spec.get("modalities")
            input_modalities = (
                _string_set(modalities.get("input")) if isinstance(modalities, dict) else set()
            )
            tool_call = features.get("tool_call")
            reasoning = features.get("reasoning")
            display_name = str(raw_spec.get("name") or model_id)[:_MODEL_STRING_MAX_LEN]
            specs.append(
                CatalogModelSpec(
                    provider=our_provider,
                    model_id=model_id,
                    display_name=display_name,
                    mode=mode,
                    context_window=_safe_context(limit.get("context")),
                    input_price_per_1m=_clamp_price_per_1m(pricing.get("input")),
                    output_price_per_1m=_clamp_price_per_1m(pricing.get("output")),
                    cached_input_price_per_1m=_clamp_price_per_1m(pricing.get("cache_read")),
                    supports_tools=bool(tool_call) if isinstance(tool_call, bool) else None,
                    supports_vision=("image" in input_modalities) if input_modalities else None,
                    supports_reasoning=bool(reasoning) if isinstance(reasoning, bool) else None,
                )
            )
    return specs, stats


def parse_models_dev_catalog(data: dict[str, Any]) -> tuple[list[CatalogModelSpec], dict[str, int]]:
    """Parse ``models.dev`` API JSON into normalized specs for supported providers."""
    return _parse_provider_map_catalog(
        data,
        provider_map=_MODELS_DEV_PROVIDER_MAP,
        pricing_key="cost",
        nested_features=False,
    )


def parse_ai_model_directory_catalog(
    data: dict[str, Any],
) -> tuple[list[CatalogModelSpec], dict[str, int]]:
    """Parse ``ai-model-directory`` JSON into normalized specs for supported providers."""
    return _parse_provider_map_catalog(
        data,
        provider_map=_AI_MODEL_DIRECTORY_PROVIDER_MAP,
        pricing_key="pricing",
        nested_features=True,
    )


def parse_litellm_catalog(
    data: dict[str, Any],
    *,
    allowed_providers: set[str] | None = None,
) -> tuple[list[CatalogModelSpec], dict[str, int]]:
    """Parse LiteLLM pricing JSON into normalized specs for supported providers."""
    specs: list[CatalogModelSpec] = []
    stats = {"skipped_unknown_provider": 0, "skipped_mode": 0, "failures": 0}
    if not isinstance(data, dict):
        return specs, stats

    for litellm_id, spec in data.items():
        if not isinstance(spec, dict):
            continue
        litellm_provider = spec.get("litellm_provider")
        our_provider = _LITELLM_PROVIDER_MAP.get(litellm_provider or "")
        if our_provider is None:
            if allowed_providers is None:
                stats["skipped_unknown_provider"] += 1
            continue
        if allowed_providers is not None and our_provider not in allowed_providers:
            continue

        mode = spec.get("mode") or ""
        if mode not in _INGESTABLE_MODES or not _provider_allows_mode(our_provider, mode):
            stats["skipped_mode"] += 1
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
        if "/" in model_id and our_provider != "openrouter":
            continue
        # Fine-tuned templates ("ft:gpt-4o-...") and non-chat specialties
        # (realtime, audio, search, computer-use) are not selectable chat models.
        if model_id.startswith("ft:") or (mode == "chat" and has_non_chat_marker(model_id)):
            stats["skipped_mode"] += 1
            continue

        model_id = model_id[:_MODEL_STRING_MAX_LEN]
        display_name = str(spec.get("display_name") or model_id)[:_MODEL_STRING_MAX_LEN]
        raw_tools = spec.get("supports_function_calling")
        raw_vision = spec.get("supports_vision")
        raw_reasoning = spec.get("supports_reasoning")
        specs.append(
            CatalogModelSpec(
                provider=our_provider,
                model_id=model_id,
                display_name=display_name,
                mode=mode,
                context_window=_safe_context(
                    spec.get("max_input_tokens") or spec.get("max_tokens")
                ),
                input_price_per_1m=_price_per_token_to_1m(spec.get("input_cost_per_token")),
                output_price_per_1m=_price_per_token_to_1m(spec.get("output_cost_per_token")),
                cached_input_price_per_1m=_price_per_token_to_1m(
                    spec.get("cache_read_input_token_cost")
                ),
                supports_tools=bool(raw_tools) if isinstance(raw_tools, bool) else None,
                supports_vision=bool(raw_vision) if isinstance(raw_vision, bool) else None,
                supports_reasoning=bool(raw_reasoning) if isinstance(raw_reasoning, bool) else None,
            )
        )
    return specs, stats


def _short_context_tier_limit(pricing: dict[str, Any]) -> Optional[int]:
    """Lowest context-tier size from ``models.dev`` ``cost.tiers``, if any.

    Providers such as Azure OpenAI double token rates past the short-context
    threshold (e.g. 272K on GPT-6.x). Capping ``context_window`` to the
    short-rate threshold keeps compaction within the metered base price.
    """
    tiers = pricing.get("tiers")
    if not isinstance(tiers, list):
        return None
    sizes: list[int] = []
    for entry in tiers:
        if not isinstance(entry, dict):
            continue
        tier = entry.get("tier")
        if isinstance(tier, dict) and str(tier.get("type") or "").lower() == "context":
            size = _safe_context(tier.get("size"))
            if size is not None:
                sizes.append(size)
    return min(sizes) if sizes else None


def parse_azure_base_metadata(
    *,
    models_dev_data: dict[str, Any] | None = None,
    litellm_data: dict[str, Any] | None = None,
) -> dict[str, CatalogModelSpec]:
    """Azure's own published pricing and capabilities keyed by lowercase base model id.

    Used only to enrich deployments an operator's Azure OpenAI / AI Services
    resource lists (whose ``model`` field names the underlying base model, e.g.
    ``DeepSeek-V4-Flash`` or ``gpt-6.1-terra``). Never invents unlisted
    deployments.
    """
    by_base: dict[str, CatalogModelSpec] = {}
    if isinstance(models_dev_data, dict):
        azure_models = (
            models_dev_data.get("azure", {}).get("models", {})
            if isinstance(models_dev_data.get("azure"), dict)
            else {}
        )
        azure_specs, _ = _parse_provider_map_catalog(
            models_dev_data,
            provider_map={"azure": "azure_openai"},
            pricing_key="cost",
            nested_features=False,
        )
        for spec in azure_specs:
            raw_spec = azure_models.get(spec.model_id) if isinstance(azure_models, dict) else None
            raw_cost = raw_spec.get("cost") if isinstance(raw_spec, dict) else None
            tier_cap = _short_context_tier_limit(raw_cost) if isinstance(raw_cost, dict) else None
            if tier_cap is not None and (
                spec.context_window is None or spec.context_window > tier_cap
            ):
                spec = CatalogModelSpec(
                    provider=spec.provider,
                    model_id=spec.model_id,
                    display_name=spec.display_name,
                    mode=spec.mode,
                    context_window=tier_cap,
                    input_price_per_1m=spec.input_price_per_1m,
                    output_price_per_1m=spec.output_price_per_1m,
                    cached_input_price_per_1m=spec.cached_input_price_per_1m,
                    supports_tools=spec.supports_tools,
                    supports_vision=spec.supports_vision,
                    supports_reasoning=spec.supports_reasoning,
                )
            by_base[spec.model_id.lower()] = spec

    if isinstance(litellm_data, dict):
        for litellm_id, raw in litellm_data.items():
            if not isinstance(raw, dict) or raw.get("litellm_provider") != "azure":
                continue
            mode = raw.get("mode") or ""
            if mode not in _INGESTABLE_MODES:
                continue
            base_id = litellm_id.removeprefix("azure/")
            if "/" in base_id or base_id.startswith("ft:"):
                continue
            if mode == "chat" and has_non_chat_marker(base_id):
                continue
            base_id = base_id[:_MODEL_STRING_MAX_LEN]
            key = base_id.lower()
            candidate = CatalogModelSpec(
                provider="azure_openai",
                model_id=base_id,
                display_name=str(raw.get("display_name") or base_id)[:_MODEL_STRING_MAX_LEN],
                mode=mode,
                context_window=_safe_context(raw.get("max_input_tokens") or raw.get("max_tokens")),
                input_price_per_1m=_price_per_token_to_1m(raw.get("input_cost_per_token")),
                output_price_per_1m=_price_per_token_to_1m(raw.get("output_cost_per_token")),
                cached_input_price_per_1m=_price_per_token_to_1m(
                    raw.get("cache_read_input_token_cost")
                ),
                supports_tools=(
                    bool(raw.get("supports_function_calling"))
                    if isinstance(raw.get("supports_function_calling"), bool)
                    else None
                ),
                supports_vision=(
                    bool(raw.get("supports_vision"))
                    if isinstance(raw.get("supports_vision"), bool)
                    else None
                ),
                supports_reasoning=(
                    bool(raw.get("supports_reasoning"))
                    if isinstance(raw.get("supports_reasoning"), bool)
                    else None
                ),
            )
            existing = by_base.get(key)
            if existing is None:
                by_base[key] = candidate
            else:
                by_base[key] = _coalesce_specs(existing, candidate)
    return by_base


def _coalesce_specs(primary: CatalogModelSpec, secondary: CatalogModelSpec) -> CatalogModelSpec:
    """Fill missing fields on ``primary`` from ``secondary`` without clobbering."""
    return CatalogModelSpec(
        provider=primary.provider,
        model_id=primary.model_id,
        display_name=(
            primary.display_name
            if primary.display_name and primary.display_name != primary.model_id
            else secondary.display_name or primary.display_name
        ),
        mode=primary.mode or secondary.mode,
        context_window=(
            primary.context_window
            if primary.context_window is not None
            else secondary.context_window
        ),
        input_price_per_1m=(
            primary.input_price_per_1m
            if primary.input_price_per_1m is not None
            else secondary.input_price_per_1m
        ),
        output_price_per_1m=(
            primary.output_price_per_1m
            if primary.output_price_per_1m is not None
            else secondary.output_price_per_1m
        ),
        cached_input_price_per_1m=(
            primary.cached_input_price_per_1m
            if primary.cached_input_price_per_1m is not None
            else secondary.cached_input_price_per_1m
        ),
        supports_tools=(
            True
            if primary.supports_tools is True or secondary.supports_tools is True
            else primary.supports_tools
            if primary.supports_tools is not None
            else secondary.supports_tools
        ),
        supports_vision=(
            True
            if primary.supports_vision is True or secondary.supports_vision is True
            else primary.supports_vision
            if primary.supports_vision is not None
            else secondary.supports_vision
        ),
        supports_reasoning=(
            True
            if primary.supports_reasoning is True or secondary.supports_reasoning is True
            else primary.supports_reasoning
            if primary.supports_reasoning is not None
            else secondary.supports_reasoning
        ),
    )


__all__ = [
    "CatalogModelSpec",
    "_INGESTABLE_MODES",
    "_MAX_CONTEXT_WINDOW",
    "_MAX_PRICE_PER_1M",
    "_coalesce_specs",
    "_mode_from_modalities_spec",
    "_provider_allows_mode",
    "_safe_context",
    "_safe_float",
    "_string_set",
    "parse_ai_model_directory_catalog",
    "parse_azure_base_metadata",
    "parse_litellm_catalog",
    "parse_models_dev_catalog",
]
