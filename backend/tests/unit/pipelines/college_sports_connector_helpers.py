from __future__ import annotations

import asyncio
from typing import Any

import httpx


def drain(stream: Any) -> list[dict[str, Any]]:
    async def runner() -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        async for record in stream.read_records(sync_mode="full_refresh", stream_state=None):
            out.append(record.data)
        return out

    return asyncio.run(runner())


class FakeResponse:
    def __init__(self, payload: Any, status_code: int = 200) -> None:
        self._payload = payload
        self.status_code = status_code
        self.request = httpx.Request("GET", "https://example.test")
        self.headers: dict[str, str] = {}

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            response = httpx.Response(self.status_code, request=self.request)
            raise httpx.HTTPStatusError("upstream error", request=self.request, response=response)

    def json(self) -> Any:
        return self._payload


class FakeAsyncClient:
    requests: list[dict[str, Any]] = []
    payload: Any = []
    payloads: dict[str, Any] = {}

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        self.headers = kwargs.get("headers") or {}

    async def __aenter__(self) -> "FakeAsyncClient":
        return self

    async def __aexit__(self, *_args: Any) -> None:
        return None

    async def request(
        self,
        method: str,
        url: str,
        params: dict[str, Any] | None = None,
        **_kwargs: Any,
    ) -> FakeResponse:
        assert method == "GET"
        self.requests.append(
            {"url": url, "params": dict(params or {}), "headers": dict(self.headers)}
        )
        return FakeResponse(self.payloads.get(url, self.payload))

    async def get(self, url: str, params: dict[str, Any] | None = None) -> FakeResponse:
        return await self.request("GET", url, params=params)


def reset_fake_client() -> None:
    FakeAsyncClient.requests = []
    FakeAsyncClient.payload = []
    FakeAsyncClient.payloads = {}


def http_status_error(
    status: int,
    headers: dict[str, str] | None = None,
) -> httpx.HTTPStatusError:
    request = httpx.Request("GET", "https://api.collegefootballdata.com/teams")
    response = httpx.Response(status, request=request, headers=headers or {}, text="boom")
    return httpx.HTTPStatusError("boom", request=request, response=response)
