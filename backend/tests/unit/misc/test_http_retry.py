from __future__ import annotations

import asyncio
from typing import Any

import httpx
import pytest
import requests

from backend.core.connectors.sources.http_retry import (
    async_httpx_request_with_retries,
    async_httpx_stream_request_with_retries,
    httpx_request_with_retries,
    requests_request_with_retries,
)

pytestmark = pytest.mark.unit


def _response(status_code: int, *, retry_after: str | None = None) -> httpx.Response:
    headers = {"Retry-After": retry_after} if retry_after is not None else {}
    request = httpx.Request("GET", "https://provider.test/resource")
    return httpx.Response(status_code, headers=headers, request=request)


def _requests_response(status_code: int, *, retry_after: str | None = None) -> requests.Response:
    response = requests.Response()
    response.status_code = status_code
    if retry_after is not None:
        response.headers["Retry-After"] = retry_after
    return response


class _AsyncClient:
    def __init__(self, responses: list[httpx.Response]) -> None:
        self.responses = responses
        self.calls: list[dict[str, Any]] = []

    async def request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        self.calls.append({"method": method, "url": url, "kwargs": kwargs})
        return self.responses.pop(0)


class _FlakyAsyncClient:
    def __init__(self, failures: list[httpx.HTTPError], response: httpx.Response) -> None:
        self.failures = failures
        self.response = response
        self.calls: list[dict[str, Any]] = []

    async def request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        self.calls.append({"method": method, "url": url, "kwargs": kwargs})
        if self.failures:
            raise self.failures.pop(0)
        return self.response


class _AsyncStreamClient:
    def __init__(self, responses: list[httpx.Response]) -> None:
        self.responses = responses
        self.calls: list[dict[str, Any]] = []

    def build_request(self, method: str, url: str, **kwargs: Any) -> httpx.Request:
        self.calls.append({"method": method, "url": url, "kwargs": kwargs})
        return httpx.Request(method, url)

    async def send(self, request: httpx.Request, *, stream: bool) -> httpx.Response:
        del request
        assert stream is True
        return self.responses.pop(0)


class _SyncClient:
    def __init__(self, responses: list[httpx.Response]) -> None:
        self.responses = responses
        self.calls: list[dict[str, Any]] = []

    def request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        self.calls.append({"method": method, "url": url, "kwargs": kwargs})
        return self.responses.pop(0)


class _FlakySyncClient:
    def __init__(self, failures: list[httpx.HTTPError], response: httpx.Response) -> None:
        self.failures = failures
        self.response = response
        self.calls: list[dict[str, Any]] = []

    def request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        self.calls.append({"method": method, "url": url, "kwargs": kwargs})
        if self.failures:
            raise self.failures.pop(0)
        return self.response


def test_async_httpx_request_retries_429_with_retry_after() -> None:
    sleeps: list[float] = []
    client = _AsyncClient([_response(429, retry_after="3"), _response(200)])

    async def fake_sleep(delay: float) -> None:
        sleeps.append(delay)

    async def run() -> httpx.Response:
        return await async_httpx_request_with_retries(
            client,  # type: ignore[arg-type]
            "GET",
            "https://provider.test/resource",
            params={"year": 1926},
            sleep=fake_sleep,
        )

    result = asyncio.run(run())

    assert result.status_code == 200
    assert sleeps == [3.0]
    assert [call["kwargs"] for call in client.calls] == [
        {"params": {"year": 1926}},
        {"params": {"year": 1926}},
    ]


def test_async_httpx_request_returns_final_429_after_attempt_budget() -> None:
    sleeps: list[float] = []
    client = _AsyncClient([_response(429), _response(429), _response(429)])

    async def fake_sleep(delay: float) -> None:
        sleeps.append(delay)

    async def run() -> httpx.Response:
        return await async_httpx_request_with_retries(
            client,  # type: ignore[arg-type]
            "GET",
            "https://provider.test/resource",
            max_attempts=3,
            base_delay_seconds=2.0,
            sleep=fake_sleep,
        )

    result = asyncio.run(run())

    assert result.status_code == 429
    assert sleeps == [2.0, 4.0]
    assert len(client.calls) == 3


def test_async_httpx_request_reports_each_rate_limited_response() -> None:
    sleeps: list[float] = []
    observations: list[tuple[int, int, int, float | None]] = []
    client = _AsyncClient([_response(429), _response(429)])

    async def fake_sleep(delay: float) -> None:
        sleeps.append(delay)

    async def run() -> httpx.Response:
        return await async_httpx_request_with_retries(
            client,  # type: ignore[arg-type]
            "GET",
            "https://provider.test/resource",
            max_attempts=2,
            on_rate_limit=lambda response, attempt, maximum, delay: observations.append(
                (response.status_code, attempt, maximum, delay)
            ),
            sleep=fake_sleep,
        )

    result = asyncio.run(run())

    assert result.status_code == 429
    assert observations == [(429, 1, 2, 2.0), (429, 2, 2, 4.0)]
    assert sleeps == [2.0]


def test_async_httpx_request_leaves_long_retry_after_for_scheduler() -> None:
    sleeps: list[float] = []
    client = _AsyncClient([_response(429, retry_after="120")])

    async def fake_sleep(delay: float) -> None:
        sleeps.append(delay)

    async def run() -> httpx.Response:
        return await async_httpx_request_with_retries(
            client,  # type: ignore[arg-type]
            "GET",
            "https://provider.test/resource",
            max_delay_seconds=60.0,
            sleep=fake_sleep,
        )

    result = asyncio.run(run())

    assert result.status_code == 429
    assert sleeps == []
    assert len(client.calls) == 1


def test_async_httpx_request_retries_opted_in_statuses() -> None:
    sleeps: list[float] = []
    client = _AsyncClient([_response(503), _response(200)])

    async def fake_sleep(delay: float) -> None:
        sleeps.append(delay)

    async def run() -> httpx.Response:
        return await async_httpx_request_with_retries(
            client,  # type: ignore[arg-type]
            "GET",
            "https://provider.test/resource",
            retry_status_codes={429, 503},
            sleep=fake_sleep,
        )

    result = asyncio.run(run())

    assert result.status_code == 200
    assert sleeps == [2.0]
    assert len(client.calls) == 2


def test_async_httpx_request_retries_opted_in_transport_errors() -> None:
    sleeps: list[float] = []
    request = httpx.Request("GET", "https://provider.test/resource")
    client = _FlakyAsyncClient(
        [httpx.ConnectError("reset", request=request)],
        _response(200),
    )

    async def fake_sleep(delay: float) -> None:
        sleeps.append(delay)

    async def run() -> httpx.Response:
        return await async_httpx_request_with_retries(
            client,  # type: ignore[arg-type]
            "GET",
            "https://provider.test/resource",
            retry_exceptions=(httpx.NetworkError,),
            sleep=fake_sleep,
        )

    result = asyncio.run(run())

    assert result.status_code == 200
    assert sleeps == [2.0]
    assert len(client.calls) == 2


def test_async_httpx_stream_request_retries_429_and_returns_open_response() -> None:
    sleeps: list[float] = []
    client = _AsyncStreamClient(
        [
            _response(429, retry_after="1"),
            httpx.Response(200, content=b"%PDF data", request=httpx.Request("GET", "x:")),
        ]
    )

    async def fake_sleep(delay: float) -> None:
        sleeps.append(delay)

    async def run() -> bytes:
        response = await async_httpx_stream_request_with_retries(
            client,  # type: ignore[arg-type]
            "GET",
            "https://provider.test/file.pdf",
            sleep=fake_sleep,
        )
        try:
            return await response.aread()
        finally:
            await response.aclose()

    assert asyncio.run(run()) == b"%PDF data"
    assert sleeps == [1.0]
    assert len(client.calls) == 2


def test_sync_httpx_request_retries_429() -> None:
    sleeps: list[float] = []
    client = _SyncClient([_response(429), _response(200)])

    result = httpx_request_with_retries(
        client,  # type: ignore[arg-type]
        "GET",
        "https://provider.test/resource",
        max_attempts=2,
        sleep=sleeps.append,
    )

    assert result.status_code == 200
    assert sleeps == [2.0]
    assert len(client.calls) == 2


def test_sync_httpx_request_retries_opted_in_transient_exceptions() -> None:
    sleeps: list[float] = []
    client = _FlakySyncClient([httpx.ReadTimeout("slow provider")], _response(200))

    result = httpx_request_with_retries(
        client,  # type: ignore[arg-type]
        "GET",
        "https://provider.test/resource",
        max_attempts=2,
        retry_exceptions=(httpx.TimeoutException,),
        sleep=sleeps.append,
    )

    assert result.status_code == 200
    assert sleeps == [2.0]
    assert len(client.calls) == 2


def test_requests_request_retries_429() -> None:
    sleeps: list[float] = []
    responses = [_requests_response(429, retry_after="5"), _requests_response(200)]
    calls: list[dict[str, Any]] = []

    def fake_request(method: str, url: str, **kwargs: Any) -> requests.Response:
        calls.append({"method": method, "url": url, "kwargs": kwargs})
        return responses.pop(0)

    result = requests_request_with_retries(
        "POST",
        "https://provider.test/resource",
        json={"cursor": "abc"},
        request=fake_request,
        sleep=sleeps.append,
    )

    assert result.status_code == 200
    assert sleeps == [5.0]
    assert [call["kwargs"] for call in calls] == [
        {"json": {"cursor": "abc"}},
        {"json": {"cursor": "abc"}},
    ]
