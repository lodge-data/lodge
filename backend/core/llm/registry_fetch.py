"""External catalog fetching for the LLM model registry."""

from __future__ import annotations

import json
from typing import Any

from backend.core.llm.registry_constants import (
    _CATALOG_RESPONSE_MAX_BYTES,
    AI_MODEL_DIRECTORY_URL,
    LITELLM_PRICES_URL,
    MODELS_DEV_URL,
)


def _fetch_catalog_json(url: str) -> dict[str, Any]:
    """Pull a public model catalog JSON document. Caller catches exceptions.

    Streams the response and aborts if the body exceeds
    `_CATALOG_RESPONSE_MAX_BYTES`, so a compromised or misconfigured
    upstream cannot exhaust api container memory.
    """
    import httpx

    from backend.core.io.http_body import bounded_request_headers, iter_bounded_body

    with httpx.Client(timeout=30.0) as client:
        with client.stream("GET", url, headers=bounded_request_headers()) as response:
            response.raise_for_status()
            buffer = bytearray()
            for chunk in iter_bounded_body(response, _CATALOG_RESPONSE_MAX_BYTES):
                buffer.extend(chunk)
                if len(buffer) > _CATALOG_RESPONSE_MAX_BYTES:
                    raise RuntimeError(
                        f"Model catalog response exceeded {_CATALOG_RESPONSE_MAX_BYTES} bytes; "
                        "aborting"
                    )
            return json.loads(buffer.decode("utf-8"))


def fetch_models_dev() -> dict[str, Any]:
    """Pull models.dev's normalized provider/model catalog."""
    return _fetch_catalog_json(MODELS_DEV_URL)


def fetch_ai_model_directory() -> dict[str, Any]:
    """Pull ai-model-directory's normalized provider/model payload."""
    return _fetch_catalog_json(AI_MODEL_DIRECTORY_URL)


def fetch_litellm_pricing() -> dict[str, Any]:
    """Pull LiteLLM's public pricing JSON."""
    return _fetch_catalog_json(LITELLM_PRICES_URL)


__all__ = [
    "fetch_ai_model_directory",
    "fetch_litellm_pricing",
    "fetch_models_dev",
    "_fetch_catalog_json",
]
