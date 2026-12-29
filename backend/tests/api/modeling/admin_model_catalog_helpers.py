from __future__ import annotations

import json

import respx
from httpx import Response

MODELS_DEV_URL = "https://models.dev/api.json"
AI_MODEL_DIRECTORY_URL = (
    "https://raw.githubusercontent.com/The-Best-Codes/ai-model-directory/main/data/all.min.json"
)
LITELLM_URL = (
    "https://raw.githubusercontent.com/BerriAI/litellm/main/model_prices_and_context_window.json"
)


def mock_catalogs(
    mock_httpx: respx.MockRouter,
    *,
    models_dev: dict | None = None,
    ai_directory: dict | None = None,
    litellm: dict | None = None,
) -> None:
    mock_httpx.get(MODELS_DEV_URL).mock(
        return_value=Response(200, content=json.dumps(models_dev or {}))
    )
    mock_httpx.get(AI_MODEL_DIRECTORY_URL).mock(
        return_value=Response(200, content=json.dumps(ai_directory or {}))
    )
    mock_httpx.get(LITELLM_URL).mock(return_value=Response(200, content=json.dumps(litellm or {})))
