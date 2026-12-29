"""Constants for the LLM model registry."""

from __future__ import annotations

MODELS_DEV_URL = "https://models.dev/api.json"
AI_MODEL_DIRECTORY_URL = (
    "https://raw.githubusercontent.com/The-Best-Codes/ai-model-directory/main/data/all.min.json"
)
LITELLM_PRICES_URL = (
    "https://raw.githubusercontent.com/BerriAI/litellm/main/model_prices_and_context_window.json"
)

# Hard cap on upstream JSON response bodies. A compromised or misconfigured
# source serving a multi-GB blob must not be allowed to exhaust memory inside
# the api container.
_CATALOG_RESPONSE_MAX_BYTES = 50 * 1024 * 1024

# Column length cap for display_name / model_id. Matches the VARCHAR(256)
# length on LLMModel and guards against malformed upstream entries whose
# raw keys would otherwise fail at insert-time.
_MODEL_STRING_MAX_LEN = 256

# pg advisory lock ID held for the duration of the one-shot initial refresh.
# Prevents N concurrent uvicorn workers from each firing the refresh on boot
# (each worker runs lifespan independently). The constant is project-specific
# and reserved — do not reuse for other advisory locks.
_INITIAL_REFRESH_LOCK_ID = 7_319_614_207_839_284_921

# External catalogs use their own provider names. Map to our executable
# provider registry so catalog data can update model metadata without
# silently enabling new runtime providers or API hosts.
_MODELS_DEV_PROVIDER_MAP = {
    "openai": "openai",
    "anthropic": "anthropic",
    "google": "google_ai_studio",
    "xai": "xai",
    "mistral": "mistral",
    "deepseek": "deepseek",
    "minimax": "minimax",
    "openrouter": "openrouter",
}

_AI_MODEL_DIRECTORY_PROVIDER_MAP = {
    "openai": "openai",
    "anthropic": "anthropic",
    "google": "google_ai_studio",
    "xai": "xai",
    "mistral": "mistral",
    "deepseek": "deepseek",
    "openrouter": "openrouter",
}

_LITELLM_PROVIDER_MAP = {
    "openai": "openai",
    "anthropic": "anthropic",
    "gemini": "google_ai_studio",
    "xai": "xai",
    "mistral": "mistral",
    "deepseek": "deepseek",
    "minimax": "minimax",
    "openrouter": "openrouter",
}

_LITELLM_PROVIDER_PREFIXES = {
    "google_ai_studio": ("gemini/",),
    "anthropic": ("anthropic/",),
    "xai": ("xai/",),
    "mistral": ("mistral/",),
    "deepseek": ("deepseek/",),
    "minimax": ("minimax/",),
    "openrouter": ("openrouter/",),
}

_PROVIDER_INGESTABLE_MODES = {
    # Lodge's embedding execution path is OpenAI / Azure / seeded Google only.
    # Keep non-callable embedding models out of the admin embedding dropdown.
    "anthropic": {"chat"},
    "google_ai_studio": {"chat"},
    "xai": {"chat"},
    "mistral": {"chat"},
    "deepseek": {"chat"},
    "minimax": {"chat"},
    "openrouter": {"chat"},
}

#: Marks a model id or name as something other than a chat or embedding
#: model, shared by the public-catalog import and the provider lists.
_NON_CHAT_MARKERS = (
    "moderation",
    "transcribe",
    "transcription",
    "whisper",
    "speech",
    "tts",
    "dall-e",
    "image",
    "audio",
    "realtime",
    "search",
    "sora",
    "computer-use",
    "davinci",
    "babbage",
    "lyria",
    "imagen",
    "veo",
)


def has_non_chat_marker(text: str) -> bool:
    lowered = text.lower()
    return any(marker in lowered for marker in _NON_CHAT_MARKERS)


__all__ = [
    "AI_MODEL_DIRECTORY_URL",
    "LITELLM_PRICES_URL",
    "MODELS_DEV_URL",
    "_AI_MODEL_DIRECTORY_PROVIDER_MAP",
    "_CATALOG_RESPONSE_MAX_BYTES",
    "_INITIAL_REFRESH_LOCK_ID",
    "_LITELLM_PROVIDER_MAP",
    "_LITELLM_PROVIDER_PREFIXES",
    "_MODELS_DEV_PROVIDER_MAP",
    "_MODEL_STRING_MAX_LEN",
    "_PROVIDER_INGESTABLE_MODES",
    "has_non_chat_marker",
]
