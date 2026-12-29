"""Turn each provider's official model-list response into one shape.

Pure functions over decoded JSON, so every provider's format is tested
against a recorded payload without the network. A field is ``None`` when
the provider's list does not say; the catalog sync then keeps whatever the
row already knows rather than guessing.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

from backend.core.llm.registry_catalog import (
    _MAX_PRICE_PER_1M,
    _safe_context,
    _safe_float,
    _string_set,
)
from backend.core.llm.registry_constants import _MODEL_STRING_MAX_LEN, has_non_chat_marker


@dataclass(frozen=True)
class ListedModel:
    """One model as the provider's own list describes it."""

    model_id: str
    #: ``chat``, ``embedding``, or ``""`` for anything else (images, audio).
    mode: str
    display_name: Optional[str] = None
    context_window: Optional[int] = None
    input_price_per_1m: Optional[float] = None
    output_price_per_1m: Optional[float] = None
    cached_input_price_per_1m: Optional[float] = None
    supports_tools: Optional[bool] = None
    supports_vision: Optional[bool] = None
    supports_reasoning: Optional[bool] = None
    #: False when the provider still serves the model but no longer offers it
    #: for new selection (Codex hides older models). Such a model keeps an
    #: existing row alive but is never added as a new one.
    offered: bool = True
    #: Underlying base model id when the provider addresses models by a custom
    #: deployment name (Azure OpenAI). Used to look up official Azure pricing
    #: and capabilities without inventing unlisted deployments.
    base_model: Optional[str] = None


def mode_from_model_id(model_id: str) -> str:
    """Classify a bare model id when the provider gives nothing else."""
    lowered = model_id.lower()
    if "embedding" in lowered:
        return "embedding"
    if has_non_chat_marker(lowered):
        return ""
    return "chat"


def _clean_str(value: Any) -> Optional[str]:
    if not isinstance(value, str) or not value.strip():
        return None
    return value.strip()[:_MODEL_STRING_MAX_LEN]


def _entries(payload: Any, key: str) -> list[dict[str, Any]]:
    if not isinstance(payload, dict):
        raise ValueError(f"model list is not a JSON object with {key!r}")
    entries = payload.get(key)
    if not isinstance(entries, list):
        raise ValueError(f"model list has no {key!r} array")
    return [entry for entry in entries if isinstance(entry, dict)]


def _per_token_to_per_1m(value: Any) -> Optional[float]:
    per_token = _safe_float(value)
    if per_token is None:
        return None
    return min(per_token * 1_000_000, _MAX_PRICE_PER_1M)


def parse_openai_compatible(payload: Any) -> list[ListedModel]:
    """``GET /v1/models`` on OpenAI, MiniMax and OpenAI-compatible endpoints.

    The list names ids only: capabilities, context and prices come from the
    public catalogs or the existing row.
    """
    models = []
    for entry in _entries(payload, "data"):
        model_id = _clean_str(entry.get("id"))
        if model_id is not None:
            models.append(ListedModel(model_id=model_id, mode=mode_from_model_id(model_id)))
    return models


def parse_anthropic_models_page(payload: Any) -> tuple[list[ListedModel], Optional[str]]:
    """One page of Anthropic ``GET /v1/models``; returns models and next ``after_id``."""
    models = []
    for entry in _entries(payload, "data"):
        model_id = _clean_str(entry.get("id"))
        if model_id is None:
            continue
        models.append(
            ListedModel(
                model_id=model_id,
                mode=mode_from_model_id(model_id),
                display_name=_clean_str(entry.get("display_name")),
            )
        )
    has_more = payload.get("has_more") is True
    last_id = _clean_str(payload.get("last_id"))
    return models, last_id if has_more and last_id is not None else None


def parse_google_models_page(payload: Any) -> tuple[list[ListedModel], Optional[str]]:
    """One page of Gemini ``models.list``; returns the models and the next page token."""
    models = []
    for entry in _entries(payload, "models"):
        raw_name = entry.get("name")
        model_id = _clean_str(
            raw_name.removeprefix("models/") if isinstance(raw_name, str) else None
        )
        if model_id is None:
            continue
        methods = _string_set(entry.get("supportedGenerationMethods"))
        if "generatecontent" in methods:
            mode = mode_from_model_id(model_id)
        elif "embedcontent" in methods:
            mode = "embedding"
        else:
            mode = ""
        thinking = entry.get("thinking")
        models.append(
            ListedModel(
                model_id=model_id,
                mode=mode,
                display_name=_clean_str(entry.get("displayName")),
                context_window=_safe_context(entry.get("inputTokenLimit")),
                supports_reasoning=thinking if isinstance(thinking, bool) else None,
            )
        )
    token = payload.get("nextPageToken")
    return models, token if isinstance(token, str) and token else None


def parse_openrouter(payload: Any) -> list[ListedModel]:
    """OpenRouter ``GET /api/v1/models``: ids, prices, context and capabilities.

    Prices are USD per token as strings; a negative price marks a router whose
    cost depends on the model it picks, so it stays unpriced.
    """
    models = []
    for entry in _entries(payload, "data"):
        model_id = _clean_str(entry.get("id"))
        if model_id is None:
            continue
        architecture = entry.get("architecture")
        architecture = architecture if isinstance(architecture, dict) else {}
        outputs = _string_set(architecture.get("output_modalities"))
        inputs = _string_set(architecture.get("input_modalities"))
        if outputs:
            mode = "chat" if outputs == {"text"} and (not inputs or "text" in inputs) else ""
        else:
            mode = mode_from_model_id(model_id)
        pricing = entry.get("pricing")
        pricing = pricing if isinstance(pricing, dict) else {}
        raw_parameters = entry.get("supported_parameters")
        parameters = _string_set(raw_parameters)
        known_parameters = isinstance(raw_parameters, list)
        models.append(
            ListedModel(
                model_id=model_id,
                mode=mode,
                display_name=_clean_str(entry.get("name")),
                context_window=_safe_context(entry.get("context_length")),
                input_price_per_1m=_per_token_to_per_1m(pricing.get("prompt")),
                output_price_per_1m=_per_token_to_per_1m(pricing.get("completion")),
                cached_input_price_per_1m=_per_token_to_per_1m(pricing.get("input_cache_read")),
                supports_tools=("tools" in parameters) if known_parameters else None,
                supports_vision=("image" in inputs) if inputs else None,
                supports_reasoning=("reasoning" in parameters) if known_parameters else None,
            )
        )
    return models


def parse_chatgpt_codex(payload: Any) -> list[ListedModel]:
    """The Codex backend's ``GET /models`` for the ChatGPT login lane.

    The lane is the ChatGPT subscription, billed per seat and not per token,
    so every model is priced at zero like the curated Codex rows. Models the
    list marks ``supported_in_api: false`` cannot be called and are left out;
    ``visibility: hide`` models are still served but no longer offered.
    """
    models = []
    for entry in _entries(payload, "models"):
        model_id = _clean_str(entry.get("slug"))
        if model_id is None or entry.get("supported_in_api") is False:
            continue
        name = _clean_str(entry.get("display_name"))
        levels = entry.get("supported_reasoning_levels")
        inputs = _string_set(entry.get("input_modalities"))
        drives_tools = any(
            entry.get(key) for key in ("shell_type", "apply_patch_tool_type", "tool_mode")
        )
        models.append(
            ListedModel(
                model_id=model_id,
                mode="chat",
                display_name=f"{name} (ChatGPT)"[:_MODEL_STRING_MAX_LEN] if name else None,
                context_window=_safe_context(entry.get("context_window")),
                input_price_per_1m=0.0,
                output_price_per_1m=0.0,
                supports_tools=True if drives_tools else None,
                supports_vision=("image" in inputs) if inputs else None,
                supports_reasoning=bool(levels) if isinstance(levels, list) else None,
                offered=entry.get("visibility") != "hide",
            )
        )
    return models


def parse_azure_deployments(payload: Any) -> list[ListedModel]:
    """Azure OpenAI data-plane deployment list for Lodge's own resource.

    Models are addressed by deployment name, so the deployment id is the
    model id. Only deployments that finished provisioning are callable.
    """
    models = []
    for entry in _entries(payload, "data"):
        model_id = _clean_str(entry.get("id"))
        status = entry.get("status")
        if model_id is None or (isinstance(status, str) and status.lower() != "succeeded"):
            continue
        base_model = _clean_str(entry.get("model")) or model_id
        models.append(
            ListedModel(
                model_id=model_id,
                mode=mode_from_model_id(base_model),
                base_model=base_model,
            )
        )
    return models


__all__ = [
    "ListedModel",
    "mode_from_model_id",
    "parse_anthropic_models_page",
    "parse_azure_deployments",
    "parse_chatgpt_codex",
    "parse_google_models_page",
    "parse_openai_compatible",
    "parse_openrouter",
]
