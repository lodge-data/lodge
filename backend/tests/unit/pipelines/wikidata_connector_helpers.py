from __future__ import annotations

import asyncio
from typing import Any

import httpx
import pytest

SAMPLE_QUERY = "SELECT ?item ?itemLabel WHERE { ?item wdt:P31 wd:Q5. } LIMIT 10"


def binding(value: str, *, type_: str = "uri", datatype: str | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {"type": type_, "value": value}
    if datatype:
        out["datatype"] = datatype
    return out


def sparql_response(
    *,
    variables: list[str],
    bindings: list[dict[str, Any]],
) -> dict[str, Any]:
    return {
        "head": {"vars": variables},
        "results": {"bindings": bindings},
    }


def config(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {"query": SAMPLE_QUERY}
    base.update(overrides)
    return base


def async_collect(agen) -> list[Any]:
    async def runner() -> list[Any]:
        return [r async for r in agen]

    return asyncio.run(runner())


def patch_clients(monkeypatch: pytest.MonkeyPatch, handler) -> None:
    transport_sync = httpx.MockTransport(handler)
    transport_async = httpx.MockTransport(handler)
    real_sync = httpx.Client.__init__
    real_async = httpx.AsyncClient.__init__

    def _sync_init(self: httpx.Client, *args: Any, **kwargs: Any) -> None:
        kwargs["transport"] = transport_sync
        real_sync(self, *args, **kwargs)

    def _async_init(self: httpx.AsyncClient, *args: Any, **kwargs: Any) -> None:
        kwargs["transport"] = transport_async
        real_async(self, *args, **kwargs)

    monkeypatch.setattr(httpx.Client, "__init__", _sync_init)
    monkeypatch.setattr(httpx.AsyncClient, "__init__", _async_init)
