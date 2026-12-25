"""Shared test helpers for Firecrawl scrape/extract/search/map/crawl.

Coverage matrix:
- Config / credential validation across all five operations
- Per-operation seed-item shape checks (URLs vs queries)
- Static error-taxonomy classification
- check_connection over httpx MockTransport (SaaS / self-hosted / auth fail)
- read_records over httpx MockTransport for each operation, including
  the crawl polling loop and the partial-on-timeout fallback
- Cross-project DataTable refusal (security)
"""

# ruff: noqa: F401

from __future__ import annotations

import asyncio
import json
import uuid
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from backend.core.connectors.sources.firecrawl import (
    FIRECRAWL_DEFAULT_BASE_URL,
    OPERATION_CRAWL,
    OPERATION_EXTRACT,
    OPERATION_MAP,
    OPERATION_SCRAPE,
    OPERATION_SEARCH,
    FirecrawlConfigError,
    FirecrawlSource,
)
from backend.core.connectors.sources.registry import SourceRegistry

pytestmark = pytest.mark.unit


def _creds() -> dict[str, Any]:
    return {"api_key": "fc-sentinel-string-should-not-appear-in-repr"}


def _scrape_config(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "operation": "scrape",
        "seed_mode": "list",
        "seed_items": ["https://example.com/a", "https://example.com/b"],
    }
    base.update(overrides)
    return base


def _search_config(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "operation": "search",
        "seed_mode": "list",
        "seed_items": ["claude code", "anthropic"],
    }
    base.update(overrides)
    return base


def _map_config(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "operation": "map",
        "seed_mode": "list",
        "seed_items": ["https://example.com"],
    }
    base.update(overrides)
    return base


def _crawl_config(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "operation": "crawl",
        "seed_mode": "list",
        "seed_items": ["https://example.com"],
        "crawl_max_wait_seconds": 30,
        "crawl_poll_interval_seconds": 1,
    }
    base.update(overrides)
    return base


def _extract_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "records": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string"},
                        "season": {"type": "string"},
                        "height_inches": {"type": ["integer", "null"]},
                    },
                    "required": ["name", "season"],
                    "additionalProperties": False,
                },
            }
        },
        "required": ["records"],
        "additionalProperties": False,
    }


def _extract_config(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "operation": "extract",
        "seed_mode": "list",
        "seed_items": ["https://example.com/roster"],
        "extraction_schema": json.dumps(_extract_schema()),
        "self_hosted_native_extraction_enabled": True,
    }
    base.update(overrides)
    return base


def _patch_async_client(monkeypatch: pytest.MonkeyPatch, handler: Any) -> None:
    real = httpx.AsyncClient
    transport = httpx.MockTransport(handler)

    def factory(*args: Any, **kwargs: Any) -> Any:
        kwargs["transport"] = transport
        return real(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", factory)


__all__ = [name for name in globals() if not name.startswith("__")]
